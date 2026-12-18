#!/usr/bin/env python3
"""Save transactions: exact bytes, backups, metadata, races and I/O failures."""
from pathlib import Path
import errno
import signal
import json
import fcntl
import os
import shutil
import stat
import struct
import subprocess
import tempfile
import unittest

from test_integration import Session, BINARY


FAULT_SHIM = r'''
#define _GNU_SOURCE
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#include <fcntl.h>
#include <dlfcn.h>
#include <errno.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <limits.h>
#include <signal.h>

static int file_path(int fd,char out[PATH_MAX]) {
    char name[80];snprintf(name,sizeof name,"/proc/self/fd/%d",fd);
    ssize_t n=readlink(name,out,PATH_MAX-1);if(n<0)return 0;out[n]=0;return 1;
}
static int fault_is(const char *name) {
    const char *active=getenv("CPYMACS_TEST_FAULT_ACTIVE");
    if(active && access(active,F_OK)!=0)return 0;
    const char *fault=getenv("CPYMACS_TEST_FAULT");return fault && !strcmp(fault,name);
}
static int primary_temp(int fd) {
    char path[PATH_MAX];return file_path(fd,path) && strstr(path,"/.cpymacs-") && !strstr(path,"/.cpymacs-backups/");
}
static int backup_temp(int fd) {
    char path[PATH_MAX];return file_path(fd,path) && strstr(path,"/.cpymacs-backups/.cpymacs-");
}
static void move_backup(int parent) {
    if(renameat(parent,".cpymacs-backups",parent,"unlinked-backups")==0)
        mkdirat(parent,".cpymacs-backups",0700);
}
int fsync(int fd) {
    static int (*real_call)(int);if(!real_call)real_call=dlsym(RTLD_NEXT,"fsync");
    struct stat st;
    if(fault_is("move_backup") && primary_temp(fd)) {
        char path[PATH_MAX];
        if(file_path(fd,path)) {
            char *leaf=strrchr(path,'/');
            if(leaf) {
                *leaf=0;
                int parent=open(path,O_DIRECTORY|O_RDONLY);
                if(parent>=0){move_backup(parent);close(parent);}
            }
        }
    }
    if((fault_is("file_sync") && primary_temp(fd)) || (fault_is("backup_sync") && backup_temp(fd))
       || (fault_is("directory_sync") && fstat(fd,&st)==0 && S_ISDIR(st.st_mode))) {errno=EIO;return -1;}
    return real_call(fd);
}
int renameat(int oldfd,const char *oldname,int newfd,const char *newname) {
    static int (*real_call)(int,const char *,int,const char *);if(!real_call)real_call=dlsym(RTLD_NEXT,"renameat");
    int primary=!strcmp(newname,"document.txt");
    if(primary && fault_is("kill_before_rename"))kill(getpid(),SIGKILL);
    int result=real_call(oldfd,oldname,newfd,newname);
    if(primary && !result && fault_is("kill_after_rename"))kill(getpid(),SIGKILL);
    if(primary && !result && fault_is("move_backup_after_replace"))move_backup(newfd);
    if(!result && fault_is("move_parent_after_replace")) {
        char directory[PATH_MAX],path[PATH_MAX],moved[PATH_MAX];const char *target=getenv("CPYMACS_TEST_TARGET");
        if(target && file_path(newfd,directory)) {
            int n=snprintf(path,sizeof path,"%s/%s",directory,newname);
            int m=snprintf(moved,sizeof moved,"%s-moved",directory);
            if(n>0 && (size_t)n<sizeof path && m>0 && (size_t)m<sizeof moved && !strcmp(path,target)) {
                if(rename(directory,moved)==0)mkdir(directory,0700);
            }
        }
    }
    return result;
}
int linkat(int oldfd,const char *oldname,int newfd,const char *newname,int flags) {
    static int (*real_call)(int,const char *,int,const char *,int);if(!real_call)real_call=dlsym(RTLD_NEXT,"linkat");
    if(fault_is("create_destination_race")) {
        int rival=openat(newfd,newname,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);
        if(rival>=0){write(rival,"concurrent",10);close(rival);}
    }
    return real_call(oldfd,oldname,newfd,newname,flags);
}
size_t fwrite(const void *data,size_t size,size_t count,FILE *stream) {
    static size_t (*real_call)(const void *,size_t,size_t,FILE *);
    if(!real_call)real_call=dlsym(RTLD_NEXT,"fwrite");
    if(fault_is("no_space") && primary_temp(fileno(stream))){errno=ENOSPC;return 0;}
    if(count>1 && fault_is("short_write") && primary_temp(fileno(stream)))
        return real_call(data,size,count/2,stream);
    if(fault_is("drop_write") && primary_temp(fileno(stream)))return count;
    return real_call(data,size,count,stream);
}
int fchmod(int fd,mode_t mode) {
    static int (*real_call)(int,mode_t);if(!real_call)real_call=dlsym(RTLD_NEXT,"fchmod");
    if(fault_is("metadata") && primary_temp(fd)){errno=EPERM;return -1;}
    if(fault_is("ignore_metadata") && primary_temp(fd))return 0;
    return real_call(fd,mode);
}
ssize_t read(int fd,void *data,size_t count) {
    static ssize_t (*real_call)(int,void *,size_t);if(!real_call)real_call=dlsym(RTLD_NEXT,"read");
    if(fault_is("reject_file_reads")) {
        const char *target=getenv("CPYMACS_TEST_TARGET");char path[PATH_MAX];
        if(primary_temp(fd) || (target && file_path(fd,path) && !strcmp(target,path))){errno=EIO;return -1;}
    }
    ssize_t n=real_call(fd,data,count);
    if(n>0 && fault_is("corrupt_temp") && primary_temp(fd))((unsigned char *)data)[0]^=1;
    if(n>0 && fault_is("move_during_readback")) {
        const char *target=getenv("CPYMACS_TEST_TARGET");
        char path[PATH_MAX],moved[PATH_MAX];
        if(target && file_path(fd,path) && !strcmp(target,path) && n>=3 && !memcmp(data,"new",3)) {
            char *leaf=strrchr(path,'/');
            if(leaf) {
                *leaf=0;
                int length=snprintf(moved,sizeof moved,"%s-moved",path);
                if(length>0 && (size_t)length<sizeof moved && rename(path,moved)==0)mkdir(path,0700);
            }
        }
    }
    return n;
}
ssize_t write(int fd,const void *data,size_t count) {
    static ssize_t (*real_call)(int,const void *,size_t);if(!real_call)real_call=dlsym(RTLD_NEXT,"write");
    if(count && fault_is("corrupt_backup") && backup_temp(fd)) {
        unsigned char *copy=malloc(count);if(!copy){errno=ENOMEM;return -1;}
        memcpy(copy,data,count);copy[0]^=1;ssize_t n=real_call(fd,copy,count);free(copy);return n;
    }
    return real_call(fd,data,count);
}
static struct stat original;
static int have_original;
static void mask_stat(const char *path,struct stat *out) {
    const char *target=getenv("CPYMACS_TEST_TARGET");
    if(fault_is("masked_stat") && target && !strcmp(target,path)) {
        if(!have_original){original=*out;have_original=1;}else *out=original;
    }
}
int fstat(int fd,struct stat *out) {
    static int (*real_call)(int,struct stat *);if(!real_call)real_call=dlsym(RTLD_NEXT,"fstat");
    int result=real_call(fd,out);char path[PATH_MAX];if(!result && file_path(fd,path))mask_stat(path,out);return result;
}
int fstatat(int dirfd,const char *name,struct stat *out,int flags) {
    static int (*real_call)(int,const char *,struct stat *,int);if(!real_call)real_call=dlsym(RTLD_NEXT,"fstatat");
    int result=real_call(dirfd,name,out,flags);char directory[PATH_MAX],path[PATH_MAX];
    if(!result && file_path(dirfd,directory)) {
        int n=snprintf(path,sizeof path,"%s/%s",directory,name);if(n>0 && (size_t)n<sizeof path)mask_stat(path,out);
    }
    return result;
}
'''


class StorageSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shim_dir = tempfile.TemporaryDirectory(prefix='cpymacs-storage-shim-')
        cls.shim = Path(cls.shim_dir.name) / 'fault.so'
        compiler = shutil.which('cc')
        if compiler and Path('/proc/self/fd').exists():
            source = Path(cls.shim_dir.name) / 'fault.c'
            source.write_text(FAULT_SHIM)
            subprocess.run([compiler, '-shared', '-fPIC', '-O2', str(source), '-o', str(cls.shim), '-ldl'], check=True, capture_output=True)
        cls.preload_prefix = ''
        if shutil.which('ldd'):
            linked = subprocess.run(['ldd', BINARY], text=True, capture_output=True).stdout
            for line in linked.splitlines():
                if 'libasan.so' in line and '=>' in line:
                    cls.preload_prefix = line.split('=>', 1)[1].strip().split()[0] + ':'

    @classmethod
    def tearDownClass(cls):
        cls.shim_dir.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cpymacs-save-safety-')
        self.directory = Path(self.temp.name)
        self.sessions = []

    def tearDown(self):
        try:
            for session in self.sessions:
                session.close()
        finally:
            self.temp.cleanup()

    def session(self, path=None, *, fault=None, config=None, mode='safety', fault_active=None):
        args = ['--no-python'] if config is None else ['--config', config]
        if mode is not None:
            args.append('--' + mode)
        if path is not None:
            args.append(path)
        env = os.environ.copy()
        env.pop('CPYMACS_MODE', None)
        env['CPYMACS_RECOVERY'] = '0'
        if fault:
            if not self.shim.exists():
                self.skipTest('fault injection requires a C compiler and Linux procfs')
            env['LD_PRELOAD'] = self.preload_prefix + str(self.shim)
            env['CPYMACS_TEST_FAULT'] = fault
            if fault_active is not None:
                env['CPYMACS_TEST_FAULT_ACTIVE'] = str(fault_active)
            if path is not None:
                env['CPYMACS_TEST_TARGET'] = str(path)
        session = Session(*args, env=env)
        self.sessions.append(session)
        return session

    def path(self, content=b'old version', name='document.txt'):
        path = self.directory / name
        path.write_bytes(content)
        return path

    def backups(self):
        folder = self.directory / '.cpymacs-backups'
        return sorted(folder.iterdir()) if folder.exists() else []

    def assert_no_temporary_files(self):
        self.assertEqual([p for p in self.directory.glob('.cpymacs-*') if p.name != '.cpymacs-backups'], [])
        folder = self.directory / '.cpymacs-backups'
        if folder.exists():
            self.assertEqual(list(folder.glob('.cpymacs-*')), [])

    def test_three_verified_private_backup_generations(self):
        path = self.path()
        session = self.session(path)
        for n in range(1, 5):
            session.set(f'version {n}')
            session.request('save')
        backups = self.backups()
        self.assertEqual(len(backups), 3)
        for generation, expected in ((1, b'version 3'), (2, b'version 2'), (3, b'version 1')):
            backup = next(p for p in backups if p.suffix == f'.{generation}')
            self.assertEqual(backup.read_bytes(), expected)
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.directory / '.cpymacs-backups').stat().st_mode), 0o700)
        self.assertEqual(path.read_bytes(), b'version 4')
        self.assert_no_temporary_files()

    def test_unchanged_save_keeps_inode_and_backup_generations(self):
        path = self.path()
        session = self.session(path)
        old = path.stat()
        session.request('save')
        self.assertEqual(path.stat().st_ino, old.st_ino)
        self.assertEqual(path.stat().st_mtime_ns, old.st_mtime_ns)
        self.assertEqual(self.backups(), [])
        session.set('new version')
        session.request('save')
        backups = {p.name: p.read_bytes() for p in self.backups()}
        for _ in range(3):
            session.request('save')
        self.assertEqual({p.name: p.read_bytes() for p in self.backups()}, backups)

    def test_saved_bytes_and_backup_keep_bom_mixed_eols_and_no_final_newline(self):
        original = b'\xef\xbb\xbf' + ('日e\u0301\r\nA\rB\n' * 10000 + '\t tail  ').encode()
        path = self.path(original)
        session = self.session(path)
        session.keys('M->', '!')
        session.request('save')
        self.assertEqual(path.read_bytes(), original + b'!')
        self.assertEqual(self.backups()[0].read_bytes(), original)

    def test_hardlink_is_refused_even_when_forced(self):
        path = self.path()
        alias = self.directory / 'alias'
        os.link(path, alias)
        session = self.session(path)
        session.set('new version')
        for force in (False, True):
            response = session.request('save', force=force, expected=False)
            self.assertIn('hard-linked', response['error'])
            self.assertEqual(path.read_bytes(), b'old version')
            self.assertEqual(alias.read_bytes(), b'old version')
            self.assertTrue(session.pane['modified'])
        session.request('save', path=str(self.directory / 'separate.txt'))
        self.assertEqual((self.directory / 'separate.txt').read_bytes(), b'new version')

    def test_retargeted_existing_leaf_symlink_is_never_followed(self):
        path = self.path()
        victim = self.path(b'keep victim', 'victim')
        session = self.session(path)
        session.set('unsaved')
        path.unlink()
        path.symlink_to(victim)
        for force in (False, True):
            response = session.request('save', force=force, expected=False)
            self.assertIn('symbolic link', response['error'])
            self.assertTrue(path.is_symlink())
            self.assertEqual(victim.read_bytes(), b'keep victim')

    def test_mode_owner_group_and_extended_attributes_survive_replacement(self):
        if not hasattr(os, 'setxattr'):
            self.skipTest('requires Linux extended attributes')
        path = self.path()
        path.chmod(0o751)
        try:
            os.setxattr(path, 'user.cpymacs-test', b'value\x00with\xffbytes')
        except OSError as error:
            if error.errno in (errno.ENOTSUP, errno.EOPNOTSUPP):
                self.skipTest('filesystem has no extended attributes')
            raise
        old = path.stat()
        session = self.session(path)
        session.set('new version')
        session.request('save')
        current = path.stat()
        self.assertEqual((current.st_uid, current.st_gid, stat.S_IMODE(current.st_mode)),
                         (old.st_uid, old.st_gid, stat.S_IMODE(old.st_mode)))
        self.assertEqual(os.getxattr(path, 'user.cpymacs-test'), b'value\x00with\xffbytes')

    def test_sha256_detects_external_edit_even_if_stat_is_stale(self):
        path = self.path(b'first')
        session = self.session(path, fault='masked_stat')
        session.set('local copy')
        path.write_bytes(b'other')
        response = session.request('save', expected=False)
        self.assertIn('verification', response['error'])
        self.assertEqual(path.read_bytes(), b'other')
        self.assertEqual(session.text(), 'local copy')
        self.assertTrue(session.pane['modified'])
        self.assert_no_temporary_files()

    def test_new_file_honors_umask(self):
        path = self.directory / 'new.txt'
        session = self.session(path)
        session.set('new')
        session.request('save')
        mask = os.umask(0)
        os.umask(mask)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o666 & ~mask)
        self.assertEqual(self.backups(), [])
        self.assert_no_temporary_files()

    def test_backup_directory_symlink_or_public_permissions_refuse_save(self):
        for kind in ('link', 'public'):
            with self.subTest(kind=kind):
                folder = self.directory / '.cpymacs-backups'
                if kind == 'link':
                    other = self.directory / 'other'
                    other.mkdir()
                    folder.symlink_to(other, target_is_directory=True)
                else:
                    folder.mkdir(mode=0o755)
                    folder.chmod(0o755)
                path = self.path(name=f'{kind}.txt')
                session = self.session(path)
                session.set('new')
                response = session.request('save', expected=False)
                self.assertIn('Backup', response['error'])
                self.assertEqual(path.read_bytes(), b'old version')
                if folder.is_symlink():
                    folder.unlink()
                else:
                    folder.rmdir()

    def test_before_save_disk_race_is_rejected_even_with_force(self):
        path = self.path()
        config = self.directory / 'race.py'
        config.write_text('from cpymacs import api\n'
                          'from pathlib import Path\n'
                          f'api.on("before_save", lambda api: Path({str(path)!r}).write_text("external concurrent edit"))\n')
        session = self.session(path, config=config)
        session.set('new version')
        session.request('save', force=True, expected=False)
        self.assertEqual(path.read_bytes(), b'external concurrent edit')
        self.assertTrue(session.pane['modified'])
        self.assert_no_temporary_files()

    def test_kill_at_commit_boundary(self):
        if not self.shim.exists():
            self.skipTest('fault injection requires a C compiler and Linux procfs')
        update = "日\t " * 50000
        requests = b"".join(json.dumps(op, ensure_ascii=False).encode() + b"\n" for op in
                            [{"op":"set_text", "text":update, "no_snapshot":True}, {"op":"save"}])
        for mode in ("--fast", "--safety"):
            for when in ("before", "after"):
                with self.subTest(mode=mode, when=when), tempfile.TemporaryDirectory(dir=self.directory) as tmp:
                    f = Path(tmp) / "document.txt"
                    f.write_bytes(b"before")
                    env = dict(os.environ, CPYMACS_RECOVERY="0", LD_PRELOAD=self.preload_prefix + str(self.shim),
                               CPYMACS_TEST_FAULT=f"kill_{when}_rename")
                    p = subprocess.run([BINARY, mode, "--batch", "--no-python", f],
                                       input=requests, env=env, capture_output=True, timeout=10)
                    self.assertEqual(p.returncode, -signal.SIGKILL, p.stderr)
                    self.assertEqual(f.read_bytes(), b"before" if when == "before" else update.encode())
                    self.assertFalse(any(x.is_symlink() for x in Path(tmp).iterdir()))

    def test_failed_write_verification_sync_or_metadata_preserves_original(self):
        for fault in ('file_sync', 'backup_sync', 'metadata', 'ignore_metadata', 'corrupt_temp', 'corrupt_backup', 'no_space'):
            with self.subTest(fault=fault):
                path = self.path(name=f'{fault}.txt')
                old_inode = path.stat().st_ino
                session = self.session(path, fault=fault)
                session.set('new version')
                response = session.request('save', expected=False)
                self.assertIn('original file kept', response['error'])
                self.assertEqual(path.read_bytes(), b'old version')
                self.assertEqual(path.stat().st_ino, old_inode)
                self.assertTrue(session.pane['modified'])
                self.assertEqual(session.text(), 'new version')
                self.assert_no_temporary_files()

    def test_short_write_keeps_undo_redo_and_allows_retry_in_both_modes(self):
        for mode in ('fast', 'safety'):
            with self.subTest(mode=mode):
                path = self.path(name=f'short-{mode}.txt')
                flag = self.directory / f'fail-{mode}'
                session = self.session(path, mode=mode, fault='short_write', fault_active=flag)
                draft = '編集中\t  \r\n' * 9000
                session.set(draft)
                flag.touch()
                session.request('save', expected=False)
                self.assertEqual(path.read_bytes(), b'old version')
                self.assertTrue(session.pane['modified'])
                self.assert_no_temporary_files()
                session.command('undo')
                self.assertEqual(session.text(), 'old version')
                self.assertFalse(session.pane['modified'])
                session.command('redo')
                self.assertEqual(session.text(), draft)
                self.assertTrue(session.pane['modified'])
                flag.unlink()
                session.request('save')
                self.assertEqual(path.read_bytes(), draft.encode())
                self.assertFalse(session.pane['modified'])
                self.assertEqual(len(self.backups()), int(mode == 'safety'))

    def test_default_fast_mode_saves_literal_bytes_without_backups_or_approval(self):
        original = b'\xef\xbb\xbf' + '日\r\nA\rB\n'.encode()
        path = self.path(original)
        # Omit both --fast and --safety: this verifies the new default itself.
        session = self.session(path, mode=None)
        session.keys('M->')
        inserted = '\u200b\t  literal\r\nno-final-newline'
        session.request('insert', text=inserted)
        session.request('save')
        self.assertEqual(path.read_bytes(), original + inserted.encode())
        self.assertFalse(session.pane['modified'])
        self.assertEqual(self.backups(), [])
        self.assertNotIn('backup', session.state['message'])
        self.assert_no_temporary_files()

    def test_fast_save_does_not_read_original_contents_or_verify_output(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                path = self.path(name=f'fast-read-{changed}.txt')
                flag = self.directory / f'activate-read-{changed}'
                session = self.session(path, mode='fast', fault='reject_file_reads', fault_active=flag)
                if changed:
                    session.set('new version')
                previous = path.stat()
                flag.touch()
                session.request('save')
                self.assertEqual(path.read_bytes(), b'new version' if changed else b'old version')
                if not changed:
                    self.assertEqual(path.stat().st_ino, previous.st_ino)
                self.assertEqual(self.backups(), [])
        # The same injection must actively fail safety-mode disk verification.
        path = self.path(name='safety-read.txt')
        flag = self.directory / 'activate-safety-read'
        session = self.session(path, fault='reject_file_reads', fault_active=flag)
        flag.touch()
        session.request('save', expected=False)
        self.assertEqual(path.read_bytes(), b'old version')

    def test_fast_mode_ignores_unused_backup_directory(self):
        path = self.path()
        folder = self.directory / '.cpymacs-backups'
        folder.write_bytes(b'not a backup directory')
        session = self.session(path, mode='fast')
        session.set('new version')
        session.request('save')
        self.assertEqual(path.read_bytes(), b'new version')
        self.assertEqual(folder.read_bytes(), b'not a backup directory')

    def test_fast_force_save_of_clean_buffer_restores_buffer_after_external_change(self):
        path = self.path()
        session = self.session(path, mode='fast')
        self.assertFalse(session.pane['modified'])
        path.write_bytes(b'external content')
        session.request('save', expected=False)
        session.request('save', force=True)
        self.assertEqual(path.read_bytes(), b'old version')
        self.assertEqual(self.backups(), [])

    def test_fast_force_still_rejects_a_save_hook_race(self):
        path = self.path()
        config = self.directory / 'fast-race.py'
        config.write_text('from cpymacs import api\n'
                          'from pathlib import Path\n'
                          f'api.on("before_save", lambda api: Path({str(path)!r}).write_text("concurrent edit"))\n')
        session = self.session(path, mode='fast', config=config)
        session.set('new version')
        session.request('save', force=True, expected=False)
        self.assertEqual(path.read_bytes(), b'concurrent edit')
        self.assertTrue(session.pane['modified'])
        self.assertEqual(self.backups(), [])

    def test_fast_mode_keeps_utf8_hardlink_and_symlink_guards(self):
        session = self.session(mode='fast')
        for index, payload in enumerate((b'bad\x00data', b'\xff', b'\xc0\x80')):
            path = self.path(payload, f'invalid-{index}')
            session.request('open', path=str(path), expected=False)
            self.assertEqual(path.read_bytes(), payload)
        path = self.path()
        alias = self.directory / 'alias'
        os.link(path, alias)
        linked = self.session(path, mode='fast')
        linked.set('new version')
        linked.request('save', force=True, expected=False)
        self.assertEqual(alias.read_bytes(), b'old version')
        alias.unlink()
        path.unlink()
        victim = self.path(b'keep victim', 'victim')
        path.symlink_to(victim)
        linked.request('save', force=True, expected=False)
        self.assertEqual(victim.read_bytes(), b'keep victim')
        self.assertTrue(path.is_symlink())

    def test_fast_mode_preserves_metadata_and_atomic_save_failure_behavior(self):
        for fault in ('file_sync', 'metadata', 'ignore_metadata', 'drop_write', 'no_space'):
            with self.subTest(fault=fault):
                path = self.path(name=f'fast-{fault}.txt')
                path.chmod(0o640)
                original = path.stat()
                session = self.session(path, mode='fast', fault=fault)
                session.set('new version')
                response = session.request('save', expected=False)
                self.assertIn('original file kept', response['error'])
                self.assertEqual(path.read_bytes(), b'old version')
                self.assertEqual(path.stat().st_ino, original.st_ino)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
                self.assertTrue(session.pane['modified'])
                self.assertEqual(self.backups(), [])
                self.assert_no_temporary_files()

    def test_fast_directory_sync_failure_does_not_claim_nonexistent_backup(self):
        path = self.path()
        session = self.session(path, mode='fast', fault='directory_sync')
        session.set('new version')
        response = session.request('save', expected=False)
        self.assertIn('may already contain new data', response['error'])
        self.assertNotIn('.cpymacs-backups', response['error'])
        self.assertEqual(path.read_bytes(), b'new version')
        self.assertTrue(session.pane['modified'])
        self.assertEqual(self.backups(), [])

    def test_new_file_racing_creation_is_never_overwritten_in_either_mode(self):
        for mode in ('fast', 'safety'):
            with self.subTest(mode=mode):
                path = self.directory / f'new-{mode}.txt'
                session = self.session(path, mode=mode, fault='create_destination_race')
                session.set('editor contents')
                response = session.request('save', expected=False)
                self.assertIn('without overwrite', response['error'])
                self.assertEqual(path.read_bytes(), b'concurrent')
                self.assertEqual(session.text(), 'editor contents')
                self.assertTrue(session.pane['modified'])
                self.assert_no_temporary_files()

    def install_default_acl(self, directory):
        # Linux POSIX ACL xattr v2: user_obj, named user, group_obj, mask, other.
        # The named user has rwx but a zero mask; chmod must not widen that mask.
        payload = struct.pack('<I', 2)
        for tag, perms, uid in ((1, 7, 0xffffffff), (2, 7, os.getuid()), (4, 0, 0xffffffff),
                                (16, 0, 0xffffffff), (32, 0, 0xffffffff)):
            payload += struct.pack('<HHI', tag, perms, uid)
        try:
            os.setxattr(directory, 'system.posix_acl_default', payload)
        except (AttributeError, OSError) as error:
            self.skipTest(f'POSIX ACL test unavailable: {error}')

    def test_new_file_default_acl_mask_is_not_widened_by_umask_chmod(self):
        self.install_default_acl(self.directory)
        path = self.directory / 'new-acl.txt'
        session = self.session(path)
        session.set('new version')
        session.request('save')
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        payload = os.getxattr(path, 'system.posix_acl_access')
        entries = [struct.unpack_from('<HHI', payload, i) for i in range(4, len(payload), 8)]
        self.assertEqual(next(perms for tag, perms, uid in entries if tag == 16), 0)

    def test_existing_file_does_not_acquire_new_directory_acl(self):
        path = self.path()
        path.chmod(0o640)
        self.install_default_acl(self.directory)
        session = self.session(path)
        session.set('new version')
        session.request('save')
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
        self.assertNotIn('system.posix_acl_access', os.listxattr(path))

    def test_nonblocking_directory_lock_refuses_then_allows_retry(self):
        path = self.path()
        session = self.session(path)
        session.set('new version')
        directory_fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(directory_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            response = session.request('save', expected=False)
            self.assertIn('locked', response['error'])
            self.assertEqual(path.read_bytes(), b'old version')
            self.assertTrue(session.pane['modified'])
        finally:
            os.close(directory_fd)
        session.request('save')
        self.assertEqual(path.read_bytes(), b'new version')

    def test_directory_moved_by_save_hook_is_rejected_before_write(self):
        parent = self.directory / 'project'
        parent.mkdir()
        moved = self.directory / 'project-moved'
        path = parent / 'document.txt'
        path.write_bytes(b'old version')
        config = self.directory / 'move.py'
        config.write_text('from cpymacs import api\n'
                          'from pathlib import Path\n'
                          'def move(api):\n'
                          f'    Path({str(parent)!r}).rename({str(moved)!r})\n'
                          f'    Path({str(parent)!r}).mkdir()\n'
                          'api.on("before_save", move)\n')
        session = self.session(path, config=config)
        session.set('new version')
        response = session.request('save', expected=False)
        self.assertIn('directory changed', response['error'])
        self.assertFalse(path.exists())
        self.assertEqual((moved / path.name).read_bytes(), b'old version')
        self.assertTrue(session.pane['modified'])

    def test_directory_moved_after_replace_is_reported_as_uncertain(self):
        parent = self.directory / 'project'
        parent.mkdir()
        path = parent / 'document.txt'
        path.write_bytes(b'old version')
        session = self.session(path, fault='move_parent_after_replace')
        session.set('new version')
        response = session.request('save', expected=False)
        self.assertIn('may already contain new data', response['error'])
        self.assertFalse(path.exists())
        self.assertEqual((self.directory / 'project-moved' / path.name).read_bytes(), b'new version')
        self.assertTrue(session.pane['modified'])

    def test_backup_unreachable_before_commit_preserves_original(self):
        path = self.path()
        session = self.session(path, fault='move_backup')
        session.set('new version')
        response = session.request('save', expected=False)
        self.assertIn('original file kept', response['error'])
        self.assertEqual(path.read_bytes(), b'old version')
        self.assertTrue(session.pane['modified'])
        self.assertEqual(self.backups(), [])
        self.assertTrue((self.directory / 'unlinked-backups').is_dir())
        self.assert_no_temporary_files()

    def test_backup_unreachable_after_commit_keeps_draft_dirty(self):
        path = self.path()
        session = self.session(path, fault='move_backup_after_replace')
        session.set('new version')
        response = session.request('save', expected=False)
        self.assertIn('may already contain new data', response['error'])
        self.assertNotIn('previous bytes are in', response['error'])
        self.assertEqual(path.read_bytes(), b'new version')
        self.assertTrue(session.pane['modified'])
        self.assertEqual(self.backups(), [])
        self.assertTrue((self.directory / 'unlinked-backups').is_dir())

    def test_parent_moved_during_final_readback_keeps_draft_dirty(self):
        parent = self.directory / 'project'
        parent.mkdir()
        path = parent / 'document.txt'
        path.write_bytes(b'old version')
        session = self.session(path, fault='move_during_readback')
        session.set('new version')
        response = session.request('save', expected=False)
        self.assertIn('may already contain new data', response['error'])
        self.assertFalse(path.exists())
        self.assertEqual((self.directory / 'project-moved' / path.name).read_bytes(), b'new version')
        self.assertTrue(session.pane['modified'])

    def test_repeated_failed_saves_do_not_consume_older_generations(self):
        path = self.path()
        session = self.session(path)
        for n in (1, 2):
            session.set(f'version {n}')
            session.request('save')
        retry = self.session(path, fault='file_sync')
        retry.set('unsaved version 3')
        retry.request('save', expected=False)
        snapshots = {p.name: p.read_bytes() for p in self.backups()}
        self.assertEqual(set(snapshots.values()), {b'old version', b'version 1', b'version 2'})
        for _ in range(3):
            retry.request('save', expected=False)
        self.assertEqual({p.name: p.read_bytes() for p in self.backups()}, snapshots)
        self.assertEqual(path.read_bytes(), b'version 2')

    def test_directory_sync_failure_on_save_as_of_clean_buffer_marks_it_dirty(self):
        path = self.path()
        session = self.session(path, fault='directory_sync')
        self.assertFalse(session.pane['modified'])
        copy = self.directory / 'copy.txt'
        session.request('save', path=str(copy), expected=False)
        self.assertEqual(copy.read_bytes(), b'old version')
        self.assertTrue(session.pane['modified'])

    def test_directory_sync_failure_after_install_is_reported_as_uncertain(self):
        path = self.directory / 'new.txt'
        session = self.session(path, fault='directory_sync')
        session.set('new version')
        response = session.request('save', expected=False)
        self.assertIn('may already contain new data', response['error'])
        self.assertEqual(path.read_bytes(), b'new version')
        self.assertTrue(session.pane['modified'])
        self.assert_no_temporary_files()


if __name__ == '__main__':
    unittest.main()
