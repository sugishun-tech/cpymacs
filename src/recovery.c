#define _POSIX_C_SOURCE 200809L
#include "recovery.h"
#include <errno.h>
#include <fcntl.h>
#include <openssl/evp.h>
#include <openssl/rand.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define RECOVERY_INTERVAL_MS UINT64_C(30000)
#define RECOVERY_MAGIC "CPYMACS-RECOVERY-1\n"
typedef struct {
    int id;
    uint64_t revision,attempt_ms,checked_ms;
    ino_t inode;
    off_t size;
    struct timespec changed;
    bool checkpointed,attempted,durable;
    char file[96];
} RecoverySlot;
typedef struct {
    int directory;
    char *path;
    char token[33];
    uint64_t init_attempt_ms;
    bool init_attempted;
    unsigned long serial;
    RecoverySlot slots[CP_MAX_BUFFERS];
} Recovery;

static uint64_t now_ms(void) {
    struct timespec now;if(clock_gettime(CLOCK_MONOTONIC,&now)!=0)return 0;
    return (uint64_t)now.tv_sec*1000+(uint64_t)now.tv_nsec/1000000;
}
static bool recovery_enabled(Editor *e) {
    /* Startup environment option, resolved once per Editor. The fast-mode
       branch never calls this helper or allocates a recovery state. */
    if(!e->recovery_setting) {
        const char *setting=getenv("CPYMACS_RECOVERY");
        e->recovery_setting=setting && !strcmp(setting,"0")?2:1;
    }
    return e->recovery_setting==1;
}
/* Open each component without following symlinks. Parent directories may have
 * ordinary system permissions; the final checkpoint directory is owner-only. */
static int private_directory(const char *path,bool create) {
    if(!path || path[0]!='/' || !path[1]){errno=EINVAL;return -1;}
    int fd=open("/",O_RDONLY|O_DIRECTORY|O_CLOEXEC);if(fd<0)return -1;
    char *copy=xstrdup(path),*part=copy+1;
    while(*part) {
        char *end=strchr(part,'/');if(end)*end=0;
        if(!*part || !strcmp(part,".") || !strcmp(part,"..")){close(fd);free(copy);errno=EINVAL;return -1;}
        if(create) {
            if(mkdirat(fd,part,0700)==0) {
                if(fsync(fd)!=0){int error=errno;close(fd);free(copy);errno=error;return -1;}
            } else if(errno!=EEXIST){int error=errno;close(fd);free(copy);errno=error;return -1;}
        }
        int child=openat(fd,part,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
        if(child<0){int error=errno;close(fd);free(copy);errno=error;return -1;}
        close(fd);fd=child;
        if(!end)break;
        part=end+1;if(!*part){close(fd);free(copy);errno=EINVAL;return -1;}
    }
    free(copy);struct stat st;
    if(fstat(fd,&st)!=0 || st.st_uid!=geteuid() || (st.st_mode&0077)) {close(fd);errno=EPERM;return -1;}
    return fd;
}
static char *recovery_path(void) {
    const char *override=getenv("CPYMACS_RECOVERY_DIR");
    if(override && *override) {
        char *path=xstrdup(override);size_t n=strlen(path);
        while(n>1 && path[n-1]=='/')path[--n]=0;
        return path;
    }
    const char *state=getenv("XDG_STATE_HOME"),*home=getenv("HOME");
    const char *root=state && *state?state:home;
    if(!root || root[0]!='/'){errno=EINVAL;return NULL;}
    const char *tail=state && *state?"/cpymacs/recovery":"/.local/state/cpymacs/recovery";
    size_t n=strlen(root);while(n>1 && root[n-1]=='/')n--;
    if(n==1 && root[0]=='/')tail++;
    size_t suffix=strlen(tail);char *path=xmalloc(n+suffix+1);memcpy(path,root,n);memcpy(path+n,tail,suffix+1);return path;
}
static bool initialize(Recovery *r) {
    if(!r->path)r->path=recovery_path();if(!r->path)return false;
    r->directory=private_directory(r->path,true);if(r->directory<0)return false;
    unsigned char random[16];
    if(RAND_bytes(random,sizeof random)!=1){close(r->directory);r->directory=-1;errno=EIO;return false;}
    for(size_t i=0;i<sizeof random;i++)snprintf(r->token+i*2,3,"%02x",random[i]);
    return true;
}
static bool directory_named(Recovery *r) {
    int named=private_directory(r->path,false);if(named<0)return false;
    struct stat first,second;bool ok=fstat(r->directory,&first)==0 && fstat(named,&second)==0
        && first.st_dev==second.st_dev && first.st_ino==second.st_ino;
    close(named);if(!ok)errno=EBUSY;return ok;
}
static bool write_all(int fd,const void *data,size_t n) {
    const char *s=data;
    while(n) {
        ssize_t written=write(fd,s,n);if(written<0 && errno==EINTR)continue;
        if(written<=0){if(!written)errno=EIO;return false;}
        s+=(size_t)written;n-=(size_t)written;
    }
    return true;
}
static bool read_exact(int fd,void *data,size_t n) {
    char *s=data;
    while(n) {
        ssize_t received=read(fd,s,n);if(received<0 && errno==EINTR)continue;
        if(received<=0){if(!received)errno=EIO;return false;}
        s+=(size_t)received;n-=(size_t)received;
    }
    return true;
}
static bool text_digest(Buffer *b,char hex[65]) {
    EVP_MD_CTX *ctx=EVP_MD_CTX_new();if(!ctx){errno=ENOMEM;return false;}
    bool ok=EVP_DigestInit_ex(ctx,EVP_sha256(),NULL)==1;
    if(ok && b->bom)ok=EVP_DigestUpdate(ctx,"\xef\xbb\xbf",3)==1;
    char block[65536];size_t length=text_size(&b->text);
    for(size_t at=0;ok && at<length;) {
        size_t n=length-at;if(n>sizeof block)n=sizeof block;text_copy(&b->text,at,n,block);
        ok=EVP_DigestUpdate(ctx,block,n)==1;at+=n;
    }
    unsigned char digest[32];if(ok)ok=EVP_DigestFinal_ex(ctx,digest,NULL)==1;
    EVP_MD_CTX_free(ctx);if(!ok){errno=EIO;return false;}
    for(size_t i=0;i<32;i++)snprintf(hex+i*2,3,"%02x",digest[i]);return true;
}
static bool verify_snapshot(int fd,const char *header,size_t header_size,Buffer *b) {
    if(lseek(fd,0,SEEK_SET)<0)return false;
    char actual[65536],wanted[65536];size_t at=0;
    while(at<header_size) {
        size_t n=header_size-at;if(n>sizeof actual)n=sizeof actual;
        if(!read_exact(fd,actual,n))return false;
        if(memcmp(actual,header+at,n)){errno=EIO;return false;}at+=n;
    }
    if(b->bom) {
        if(!read_exact(fd,actual,3))return false;
        if(memcmp(actual,"\xef\xbb\xbf",3)){errno=EIO;return false;}
    }
    size_t length=text_size(&b->text);at=0;
    while(at<length) {
        size_t n=length-at;if(n>sizeof actual)n=sizeof actual;
        if(!read_exact(fd,actual,n))return false;text_copy(&b->text,at,n,wanted);
        if(memcmp(actual,wanted,n)){errno=EIO;return false;}at+=n;
    }
    ssize_t tail;do{tail=read(fd,actual,1);}while(tail<0 && errno==EINTR);
    if(tail){if(tail>0)errno=EIO;return false;}return true;
}
static RecoverySlot *slot_for(Recovery *r,int id) {
    RecoverySlot *empty=NULL;
    for(size_t i=0;i<CP_MAX_BUFFERS;i++) {
        if(r->slots[i].id==id)return &r->slots[i];if(!r->slots[i].id && !empty)empty=&r->slots[i];
    }
    if(empty){empty->id=id;snprintf(empty->file,sizeof empty->file,"session-%s-buffer-%d.cpr",r->token,id);}
    return empty;
}
/* A revision identifies the in-memory text only. A cleanup tool can remove
 * or truncate its last checkpoint while the buffer remains untouched. */
static bool checkpoint_present(Recovery *r,RecoverySlot *slot) {
    struct stat named;
    return directory_named(r) &&
           fstatat(r->directory,slot->file,&named,AT_SYMLINK_NOFOLLOW)==0 &&
           S_ISREG(named.st_mode) && named.st_nlink==1 && named.st_ino==slot->inode &&
           named.st_size==slot->size && named.st_ctim.tv_sec==slot->changed.tv_sec &&
           named.st_ctim.tv_nsec==slot->changed.tv_nsec;
}
static bool checkpoint(Recovery *r,RecoverySlot *slot,Buffer *b) {
    if(!directory_named(r))return false;
    char digest[65];if(!text_digest(b,digest))return false;
    size_t length=text_size(&b->text);if(length>INT64_MAX-3){errno=EFBIG;return false;}
    json_object *metadata=json_object_new_object();if(!metadata){errno=ENOMEM;return false;}
    json_object_object_add(metadata,"format",json_object_new_int(1));
    json_object_object_add(metadata,"path",b->path?json_object_new_string(b->path):NULL);
    json_object_object_add(metadata,"name",json_object_new_string(b->name));
    json_object_object_add(metadata,"buffer_id",json_object_new_int(b->id));
    json_object_object_add(metadata,"point",json_object_new_int64((int64_t)b->point));
    json_object_object_add(metadata,"revision",json_object_new_int64((int64_t)b->revision));
    json_object_object_add(metadata,"bom",json_object_new_boolean(b->bom));
    json_object_object_add(metadata,"bytes",json_object_new_int64((int64_t)length+(b->bom?3:0)));
    json_object_object_add(metadata,"sha256",json_object_new_string(digest));
    json_object_object_add(metadata,"created_unix",json_object_new_int64((int64_t)time(NULL)));
    const char *json=json_object_to_json_string_ext(metadata,JSON_C_TO_STRING_PLAIN);
    size_t json_size=strlen(json),header_size=sizeof RECOVERY_MAGIC-1+json_size+1;
    char *header=xmalloc(header_size+1);snprintf(header,header_size+1,"%s%s\n",RECOVERY_MAGIC,json);
    json_object_put(metadata);
    char temporary[128];int fd=-1;
    for(unsigned attempt=0;attempt<128;attempt++) {
        snprintf(temporary,sizeof temporary,".%s-%lu.tmp",slot->file,++r->serial);
        fd=openat(r->directory,temporary,O_RDWR|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
        if(fd>=0 || errno!=EEXIST)break;
    }
    if(fd<0){free(header);return false;}
    bool ok=write_all(fd,header,header_size);int error=ok?0:errno;
    FILE *stream=NULL;
    if(ok) {stream=fdopen(fd,"r+b");if(!stream){error=errno;ok=false;}}
    if(ok && b->bom && fwrite("\xef\xbb\xbf",1,3,stream)!=3){error=errno;ok=false;}
    if(ok && !text_write(&b->text,stream,false)){error=errno;ok=false;}
    if(stream && fflush(stream)!=0){error=errno;ok=false;}
    if(ok && !verify_snapshot(fd,header,header_size,b)){error=errno;ok=false;}
    struct stat verified;
    if(ok && (fsync(fd)!=0 || fstat(fd,&verified)!=0)){error=errno;ok=false;}
    if(stream) {if(fclose(stream)!=0 && ok){error=errno;ok=false;}} else close(fd);
    free(header);
    if(ok && !directory_named(r)){error=errno;ok=false;}
    if(ok && renameat(r->directory,temporary,r->directory,slot->file)!=0){error=errno;ok=false;}
    if(ok) {
        slot->checkpointed=true;slot->durable=false;
        struct stat named;
        if(fsync(r->directory)!=0 || !directory_named(r) ||
           fstatat(r->directory,slot->file,&named,AT_SYMLINK_NOFOLLOW)!=0){error=errno;ok=false;}
        else if(named.st_dev!=verified.st_dev || named.st_ino!=verified.st_ino ||
                named.st_size!=verified.st_size || named.st_nlink!=1 ||
                named.st_mtim.tv_sec!=verified.st_mtim.tv_sec ||
                named.st_mtim.tv_nsec!=verified.st_mtim.tv_nsec){error=EBUSY;ok=false;}
        else {
            slot->inode=named.st_ino;slot->size=named.st_size;slot->changed=named.st_ctim;
            slot->revision=b->revision;slot->durable=true;
        }
    }
    else if(unlinkat(r->directory,temporary,0)!=0 && errno!=ENOENT)
        perror("cpymacs: recovery temporary cleanup");
    if(!ok)errno=error?error:EIO;
    return ok;
}
void editor_recovery_forget(Editor *e,Buffer *b) {
    Recovery *r=e->recovery;if(!r || r->directory<0)return;
    for(size_t i=0;i<CP_MAX_BUFFERS;i++)if(r->slots[i].id==b->id) {
        if(r->slots[i].checkpointed) {
            if((unlinkat(r->directory,r->slots[i].file,0)!=0 && errno!=ENOENT) || fsync(r->directory)!=0) {
                editor_message(e,"Recovery checkpoint cleanup failed: %s",strerror(errno));
                editor_diagnostic(e->message);return;
            }
        }
        memset(&r->slots[i],0,sizeof r->slots[i]);return;
    }
}
bool editor_recovery_tick(Editor *e,bool force) {
    if(!e->safety_mode) {
        if(force)editor_message(e,"Recovery checkpoints are unavailable in fast mode; restart with --safety");
        return !force;
    }
    if(!recovery_enabled(e)) {
        if(force)editor_message(e,"Recovery checkpoints are disabled by CPYMACS_RECOVERY=0");return !force;
    }
    if(e->quit)return true;
    bool dirty=false;
    for(size_t i=0;i<e->buffer_count;i++) {
        Buffer *b=e->buffers[i];if(b->state!=b->saved_state)dirty=true;
        else editor_recovery_forget(e,b);
    }
    if(!dirty){if(force)editor_message(e,"No modified buffers need a recovery checkpoint");return true;}
    Recovery *r=e->recovery;
    if(!r){r=xmalloc(sizeof(*r));memset(r,0,sizeof(*r));r->directory=-1;e->recovery=r;}
    uint64_t now=now_ms();
    if(r->directory<0) {
        if(!force && r->init_attempted && now-r->init_attempt_ms<RECOVERY_INTERVAL_MS)return true;
        r->init_attempted=true;r->init_attempt_ms=now;
        if(!initialize(r)){editor_message(e,"Recovery checkpoint unavailable: %s (original files unchanged)",strerror(errno));return false;}
    }
    int failure=0;size_t written=0;
    for(size_t i=0;i<e->buffer_count;i++) {
        Buffer *b=e->buffers[i];if(b->state==b->saved_state)continue;
        RecoverySlot *slot=slot_for(r,b->id);
        if(!slot){if(!failure)failure=ENOSPC;continue;}
        if(!force && slot->attempted && now-slot->attempt_ms<RECOVERY_INTERVAL_MS)continue;
        if(slot->durable && slot->revision==b->revision) {
            /* Checking a healthy idle file must not delay the next edit. */
            if(!force && now-slot->checked_ms<RECOVERY_INTERVAL_MS)continue;
            slot->checked_ms=now;
            if(checkpoint_present(r,slot))continue;
        }
        slot->attempted=true;slot->attempt_ms=slot->checked_ms=now;
        if(!checkpoint(r,slot,b)) {
            if(!failure)failure=errno?errno:EIO;
            continue; /* Other buffers may still be recoverable. */
        }
        written++;
    }
    if(failure)editor_message(e,"Recovery checkpoint failed: %s (original files unchanged)",strerror(failure));
    else if(force)editor_message(e,"Recovery checkpoint complete: %zu buffer%s in %s",written,written==1?"":"s",r->path);
    return !failure;
}
void editor_recovery_destroy(Editor *e) {
    Recovery *r=e->recovery;if(!r)return;
    if(r->directory>=0)close(r->directory);free(r->path);free(r);e->recovery=NULL;
}
void editor_recovery_finish(Editor *e,bool discard) {
    if(!e->safety_mode || !recovery_enabled(e)){editor_recovery_destroy(e);return;}
    if(discard)for(size_t i=0;i<e->buffer_count;i++)editor_recovery_forget(e,e->buffers[i]);
    else if(!editor_recovery_tick(e,true))editor_diagnostic(e->message);
    editor_recovery_destroy(e);
}
