#!/usr/bin/env python3
"""Save transactions: exact bytes, backups, metadata, races and I/O failures."""
from pathlib import Path
import errno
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

static int file_path(int fd,char out[PATH_MAX]) {
    char name[80];snprintf(name,sizeof name,"/proc/self/fd/%d",fd);
    ssize_t n=readlink(name,out,PATH_MAX-1);if(n<0)return 0;out[n]=0;return 1;
}
static int fault_is(const char *name) {
    const char *fault=getenv("CPYMACS_TEST_FAULT");return fault && !strcmp(fault,name);
}
static int primary_temp(int fd) {
    char path[PATH_MAX];return file_path(fd,path) && strstr(path,"/.cpymacs-") && !strstr(path,"/.cpymacs-backups/");
}
static int backup_temp(int fd) {
    char path[PATH_MAX];return file_path(fd,path) && strstr(path,"/.cpymacs-backups/.cpymacs-");
}
int fsync(int fd) {
    static int (*real_call)(int);if(!real_call)real_call=dlsym(RTLD_NEXT,"fsync");
    struct stat st;
    if((fault_is("file_sync") && primary_temp(fd)) || (fault_is("backup_sync") && backup_temp(fd))
       || (fault_is("directory_sync") && fstat(fd,&st)==0 && S_ISDIR(st.st_mode))) {errno=EIO;return -1;}
    return real_call(fd);
}
int renameat(int oldfd,const char *oldname,int newfd,const char *newname) {
    static int (*real_call)(int,const char *,int,const char *);if(!real_call)real_call=dlsym(RTLD_NEXT,"renameat");
    int result=real_call(oldfd,oldname,newfd,newname);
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
int fchmod(int fd,mode_t mode) {
    static int (*real_call)(int,mode_t);if(!real_call)real_call=dlsym(RTLD_NEXT,"fchmod");
    if(fault_is("metadata") && primary_temp(fd)){errno=EPERM;return -1;}return real_call(fd,mode);
}
ssize_t read(int fd,void *data,size_t count) {
    static ssize_t (*real_call)(int,void *,size_t);if(!real_call)real_call=dlsym(RTLD_NEXT,"read");
    ssize_t n=real_call(fd,data,count);
    if(n>0 && fault_is("corrupt_temp") && primary_temp(fd))((unsigned char *)data)[0]^=1;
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

    def session(self, path=None, *, fault=None, config=None):
        args = ['--no-python'] if config is None else ['--config', config]
        if path is not None:
            args.append(path)
        env = None
        if fault:
            if not self.shim.exists():
                self.skipTest('fault injection requires a C compiler and Linux procfs')
            env = os.environ.copy()
            env['LD_PRELOAD'] = self.preload_prefix + str(self.shim)
            env['CPYMACS_TEST_FAULT'] = fault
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

    def test_failed_write_verification_sync_or_metadata_preserves_original(self):
        for fault in ('file_sync', 'backup_sync', 'metadata', 'corrupt_temp', 'corrupt_backup'):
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
