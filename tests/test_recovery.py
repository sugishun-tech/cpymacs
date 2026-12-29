#!/usr/bin/env python3
"""Recovery is independent of originals and never silently restores them."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import unittest

from test_integration import Session, BINARY, ROOT

RECOVER = ROOT / 'tools' / 'recover.py'
MAGIC = b'CPYMACS-RECOVERY-1\n'

CLOCK_SHIM = r'''
#define _GNU_SOURCE
#include <time.h>
#include <unistd.h>
#include <stdlib.h>
#include <dlfcn.h>
#include <sys/stat.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <limits.h>
#include <sys/syscall.h>
static int enabled_flag(const char *name) {
    const char *path=getenv(name);return path && access(path,F_OK)==0;
}
int fstatat(int fd,const char *name,struct stat *st,int flags) {
    static int (*original)(int,const char *,struct stat *,int);
    if(!original)original=dlsym(RTLD_NEXT,"fstatat");
    if(!strncmp(name,"session-",8) && enabled_flag("CPYMACS_TEST_LOOKUP_FAILURE")) {errno=EIO;return -1;}
    return original(fd,name,st,flags);
}
int fsync(int fd) {
    struct stat st;
    if(enabled_flag("CPYMACS_TEST_FAIL_DIRSYNC_FLAG") && syscall(SYS_fstat,fd,&st)==0 && S_ISDIR(st.st_mode)) {errno=EIO;return -1;}
    return (int)syscall(SYS_fsync,fd);
}
ssize_t write(int fd,const void *data,size_t count) {
    const char *directory=getenv("CPYMACS_RECOVERY_DIR");char name[80],path[PATH_MAX];
    snprintf(name,sizeof name,"/proc/self/fd/%d",fd);ssize_t length=readlink(name,path,sizeof path-1);
    if(length>0)path[length]=0;
    if(count && length>0 && directory && !strncmp(path,directory,strlen(directory))
       && (enabled_flag("CPYMACS_TEST_CORRUPT_RECOVERY_FLAG")
           || (strstr(path,"-buffer-1.cpr-") && enabled_flag("CPYMACS_TEST_FAIL_FIRST")))) {
        unsigned char *copy=malloc(count);if(!copy){errno=ENOMEM;return -1;}
        memcpy(copy,data,count);copy[0]^=1;ssize_t result=(ssize_t)syscall(SYS_write,fd,copy,count);free(copy);return result;
    }
    return (ssize_t)syscall(SYS_write,fd,data,count);
}
int clock_gettime(clockid_t clock,struct timespec *now) {
    /* ASan itself calls clock_gettime during allocator initialization. Avoid
     * dlsym here: it can allocate and recursively re-enter this fixture. */
    int result=(int)syscall(SYS_clock_gettime,clock,now);const char *flag=getenv("CPYMACS_TEST_CLOCK_FLAG");
    if(!result && clock==CLOCK_MONOTONIC && flag && access(flag,F_OK)==0)now->tv_sec+=31;
    return result;
}
'''


class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shim_temp = tempfile.TemporaryDirectory(prefix='cpymacs-recovery-clock-')
        cls.clock = Path(cls.shim_temp.name) / 'clock.so'
        compiler = shutil.which('cc')
        if compiler:
            source = Path(cls.shim_temp.name) / 'clock.c'
            source.write_text(CLOCK_SHIM)
            subprocess.run([compiler, '-shared', '-fPIC', '-O2', str(source), '-o', str(cls.clock), '-ldl'], check=True, capture_output=True)
        cls.preload_prefix = ''
        if shutil.which('ldd'):
            linked = subprocess.run(['ldd', BINARY], text=True, capture_output=True).stdout
            for line in linked.splitlines():
                if 'libasan.so' in line and '=>' in line:
                    cls.preload_prefix = line.split('=>', 1)[1].strip().split()[0] + ':'

    @classmethod
    def tearDownClass(cls):
        cls.shim_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cpymacs-recovery-test-')
        self.directory = Path(self.temp.name)
        self.recovery = self.directory / 'state' / 'recovery'
        self.sessions = []

    def tearDown(self):
        try:
            for session in self.sessions:
                session.close()
        finally:
            self.temp.cleanup()

    def session(self, path=None, mode='--safety', **settings):
        env = os.environ.copy()
        env.pop('CPYMACS_MODE', None)
        env.update(CPYMACS_RECOVERY='1', CPYMACS_RECOVERY_DIR=str(self.recovery))
        env.update(settings)
        args = ['--no-python']
        if mode is not None:
            args.insert(0, mode)
        if path is not None:
            args.append(path)
        session = Session(*args, env=env)
        self.sessions.append(session)
        return session

    def close(self, session):
        session.close()
        self.sessions.remove(session)

    def checkpoints(self):
        return sorted(self.recovery.glob('session-*.cpr')) if self.recovery.exists() else []

    def payload(self, path):
        with path.open('rb') as stream:
            self.assertEqual(stream.readline(), MAGIC)
            header = json.loads(stream.readline())
            content = stream.read()
        self.assertEqual(header['bytes'], len(content))
        self.assertEqual(header['sha256'], hashlib.sha256(content).hexdigest())
        return header, content

    def tool(self, *args, code=0):
        completed = subprocess.run([sys.executable, str(RECOVER), *map(str, args)], capture_output=True, text=True, timeout=10)
        self.assertEqual(completed.returncode, code, completed.stderr)
        return completed

    def test_fast_mode_has_no_checkpoint_side_effects_even_with_recovery_enabled(self):
        for mode in (None, '--fast'):
            with self.subTest(mode=mode):
                session = self.session(mode=mode, CPYMACS_RECOVERY='1')
                session.set('unsaved fast-mode draft')
                self.assertEqual(session.state['execution_mode'], 'fast')
                for _ in range(3):
                    response = session.request('snapshot')
                    self.assertNotIn('recovery_warning', response)
                response = session.command('recovery-checkpoint', expected=False)
                self.assertIn('fast mode', response['error'])
                self.close(session)
                self.assertFalse(self.recovery.parent.exists())

    def test_explicit_fast_mode_overrides_safety_environment_for_recovery(self):
        session = self.session(mode='--fast', CPYMACS_MODE='safety', CPYMACS_RECOVERY='1')
        session.set('fast was explicitly selected')
        self.assertEqual(session.state['execution_mode'], 'fast')
        session.command('recovery-checkpoint', expected=False)
        self.close(session)
        self.assertFalse(self.recovery.exists())

    def test_first_dirty_change_is_checkpointed_privately_without_touching_original(self):
        path = self.directory / 'file.py'
        path.write_bytes(b'original\n')
        session = self.session(path)
        self.assertEqual(self.checkpoints(), [])
        session.request('insert', text='draft ')
        records = self.checkpoints()
        self.assertEqual(len(records), 1)
        header, content = self.payload(records[0])
        self.assertEqual(content, b'draft original\n')
        self.assertEqual(header['path'], str(path))
        self.assertEqual(path.read_bytes(), b'original\n')
        self.assertEqual(stat.S_IMODE(self.recovery.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(records[0].stat().st_mode), 0o600)

    def test_rate_limit_avoids_rewriting_on_every_edit_and_eof_saves_latest(self):
        session = self.session()
        session.request('insert', text='first')
        checkpoint = self.checkpoints()[0]
        before = checkpoint.stat()
        session.request('insert', text=' second')
        self.assertEqual(checkpoint.stat().st_ino, before.st_ino)
        self.assertEqual(checkpoint.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(self.payload(checkpoint)[1], b'first')
        self.close(session)
        self.assertEqual(self.payload(checkpoint)[1], b'first second')
        self.assertEqual(list(self.recovery.glob('.*.tmp')), [])

    def test_next_operation_after_thirty_seconds_updates_checkpoint(self):
        if not self.clock.exists():
            self.skipTest('requires C compiler for monotonic clock injection')
        flag = self.directory / 'advance-clock'
        session = self.session(LD_PRELOAD=self.preload_prefix + str(self.clock), CPYMACS_TEST_CLOCK_FLAG=str(flag))
        session.set('first')
        checkpoint = self.checkpoints()[0]
        session.set('latest')
        self.assertEqual(self.payload(checkpoint)[1], b'first')
        flag.touch()
        session.request('snapshot')
        self.assertEqual(self.payload(checkpoint)[1], b'latest')

    def test_idle_checkpoint_needs_no_new_request(self):
        import time
        if not self.clock.exists():
            self.skipTest("requires a monotonic clock shim")
        flag = self.directory / "advance-clock"
        session = self.session(LD_PRELOAD=self.preload_prefix + str(self.clock), CPYMACS_TEST_CLOCK_FLAG=str(flag))
        session.set("first")
        file = self.checkpoints()[0]
        session.set("second")
        self.assertEqual(self.payload(file)[1], b"first")
        flag.touch()
        for _ in range(80):
            time.sleep(0.025)
            if self.payload(file)[1] == b"second":
                return
        self.fail("dirty buffer did not receive an idle checkpoint")

    def test_failed_checkpoint_still_attempts_other_buffers(self):
        if not self.clock.exists():
            self.skipTest('requires write fault injection')
        flag = self.directory / "corrupt-first"
        s = self.session(LD_PRELOAD=self.preload_prefix + str(self.clock), CPYMACS_TEST_FAIL_FIRST=str(flag))
        s.set("first old")
        s.set("first new")
        s.command("switch-to-buffer", "second")
        s.set("second old")
        s.set("second new")
        flag.touch()
        s.command("recovery-checkpoint", expected=False)
        self.assertEqual(sorted(self.payload(p)[1] for p in self.checkpoints()), [b"first old",b"second new"])
        flag.unlink()
        s.command("recovery-checkpoint")
        self.assertEqual(sorted(self.payload(p)[1] for p in self.checkpoints()), [b"first new",b"second new"])

    def test_manual_checkpoint_captures_latest_immediately(self):
        session = self.session()
        session.set('first')
        checkpoint = self.checkpoints()[0]
        session.set('latest')
        session.command('recovery-checkpoint')
        self.assertEqual(self.payload(checkpoint)[1], b'latest')

    def test_unchanged_revision_repairs_missing_or_truncated_checkpoints(self):
        original = self.directory / 'draft.txt'
        original.write_bytes(b'original')
        session = self.session(original)
        session.set('draft')
        checkpoint = self.checkpoints()[0]
        before = checkpoint.stat()
        session.command('recovery-checkpoint')
        self.assertEqual(checkpoint.stat().st_ino, before.st_ino)
        checkpoint.write_bytes(b'incomplete')
        session.command('recovery-checkpoint')
        self.assertEqual(self.payload(checkpoint)[1], b'draft')
        checkpoint.unlink()
        self.close(session)
        self.assertEqual(self.payload(checkpoint)[1], b'draft')
        self.assertEqual(original.read_bytes(), b'original')

    def test_due_check_repairs_lost_snapshot_without_another_edit(self):
        if not self.clock.exists():
            self.skipTest('requires monotonic clock injection')
        flag = self.directory / 'advance-clock'
        session = self.session(LD_PRELOAD=self.preload_prefix + str(self.clock),
                               CPYMACS_TEST_CLOCK_FLAG=str(flag))
        session.set('draft')
        checkpoint = self.checkpoints()[0]
        checkpoint.unlink()
        session.request('snapshot')
        self.assertFalse(checkpoint.exists())
        flag.touch()
        session.request('snapshot')
        self.assertEqual(self.payload(checkpoint)[1], b'draft')

    def test_manual_checkpoint_rejects_moved_directory_even_without_an_edit(self):
        session = self.session()
        session.set('draft')
        moved = self.directory / 'moved'
        self.recovery.rename(moved)
        self.recovery.mkdir(mode=0o700)
        session.command('recovery-checkpoint', expected=False)
        self.assertEqual(self.checkpoints(), [])
        moved.rename(self.recovery)
        session.command('recovery-checkpoint')
        self.assertEqual(self.payload(self.checkpoints()[0])[1], b'draft')

    def test_hup_and_term_checkpoint_latest_unsaved_bytes_on_exit(self):
        for sig in (signal.SIGHUP, signal.SIGTERM):
            with self.subTest(signal=sig):
                session = self.session()
                session.set(f'first {sig}')
                before = set(self.checkpoints())
                session.set(f'latest {sig}')
                session.proc.send_signal(sig)
                session.proc.wait(timeout=10)
                self.close(session)
                matching = [p for p in before if self.payload(p)[1] == f'latest {sig}'.encode()]
                self.assertEqual(len(matching), 1)

    def test_sigkill_leaves_last_completed_checkpoint_only(self):
        session = self.session()
        session.set('completed checkpoint')
        checkpoint = self.checkpoints()[0]
        session.set('more recent unsaved input')
        session.proc.kill()
        session.proc.wait(timeout=10)
        session.proc.stdin.close()
        session.proc.stdout.close()
        session.errors.close()
        self.sessions.remove(session)
        self.assertEqual(self.payload(checkpoint)[1], b'completed checkpoint')

    def test_normal_explicit_quit_discards_its_checkpoints(self):
        session = self.session()
        session.set('explicit discard')
        self.assertEqual(len(self.checkpoints()), 1)
        session.request('quit', force=True)
        self.close(session)
        self.assertEqual(self.checkpoints(), [])

    def test_successful_save_removes_checkpoint(self):
        path = self.directory / 'new.txt'
        session = self.session(path)
        session.set('draft')
        self.assertEqual(len(self.checkpoints()), 1)
        session.request('save')
        self.assertEqual(path.read_bytes(), b'draft')
        self.assertEqual(self.checkpoints(), [])

    def test_save_as_checkpoint_does_not_unlink_the_saved_file(self):
        session = self.session()
        session.set('my text')
        destination = self.checkpoints()[0]
        session.request('save', path=str(destination), force=True)
        self.assertFalse(session.pane['modified'])
        self.assertEqual(destination.read_bytes(), b'my text')
        session.set('edited later')
        self.assertEqual(destination.read_bytes(), b'my text')
        other, = set(self.checkpoints()) - {destination}
        self.assertEqual(self.payload(other)[1], b'edited later')

    def test_an_unrelated_replacement_survives_checkpoint_and_cleanup(self):
        session = self.session()
        session.set('first')
        old = self.checkpoints()[0]
        replacement = self.directory / 'foreign'
        replacement.write_bytes(b'unrelated')
        replacement.replace(old)
        session.set('second')
        session.command('recovery-checkpoint')
        self.assertEqual(old.read_bytes(), b'unrelated')
        current, = set(self.checkpoints()) - {old}
        self.assertEqual(self.payload(current)[1], b'second')
        replacement.write_bytes(b'unrelated too')
        replacement.replace(current)
        session.request('quit', force=True)
        self.close(session)
        self.assertEqual(current.read_bytes(), b'unrelated too')
        self.assertEqual(old.read_bytes(), b'unrelated')

    def test_private_copies_are_readable_even_with_a_restrictive_umask(self):
        path = self.directory / 'draft.txt'
        path.write_bytes(b'original')
        backups = self.directory / '.cpymacs-backups'
        previous = os.umask(0o777)
        try:
            session = self.session(path)
            session.set('edited')
            checkpoint = self.checkpoints()[0]
            extracted = self.directory / 'extracted'
            self.tool('--extract', checkpoint, '--output', extracted)
        finally:
            os.umask(previous)
        self.assertEqual(stat.S_IMODE(self.recovery.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(extracted.stat().st_mode), 0o600)
        self.assertEqual(extracted.read_bytes(), b'edited')
        self.assertEqual(stat.S_IMODE(checkpoint.stat().st_mode), 0o600)
        self.assertEqual(self.payload(checkpoint)[1], b'edited')
        session.request('save')
        self.assertEqual(stat.S_IMODE(backups.stat().st_mode), 0o700)
        backup, = backups.iterdir()
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        self.assertEqual(backup.read_bytes(), b'original')

    def test_checkpoint_recreation_and_hardlinks_do_not_lose_other_files(self):
        session = self.session()
        session.set('one')
        original = self.checkpoints()[0]
        original.unlink()
        original.write_bytes(b'new unrelated file')
        session.command('recovery-checkpoint')
        self.assertEqual(original.read_bytes(), b'new unrelated file')
        second, = set(self.checkpoints()) - {original}
        alias = self.directory / 'hardlink'
        os.link(second, alias)
        session.set('two')
        session.command('recovery-checkpoint')
        self.assertTrue(alias.samefile(second))
        self.assertEqual(self.payload(alias)[1], b'one')
        third, = set(self.checkpoints()) - {original, second}
        self.assertEqual(self.payload(third)[1], b'two')

    def test_failed_lookup_does_not_remove_an_unverified_checkpoint_name(self):
        if not self.clock.exists():
            self.skipTest('requires fault injection')
        flag = self.directory / 'lookup-failure'
        session = self.session(LD_PRELOAD=self.preload_prefix + str(self.clock),
                               CPYMACS_TEST_LOOKUP_FAILURE=str(flag))
        session.set('one')
        checkpoint = self.checkpoints()[0]
        flag.touch()
        session.set('two')
        session.command('recovery-checkpoint', expected=False)
        session.request('quit', force=True)
        self.close(session)
        self.assertEqual(self.payload(checkpoint)[1], b'one')

    def test_repeated_checkpoint_replacements_and_failures_release_descriptors(self):
        if not self.clock.exists():
            self.skipTest('requires fault injection')
        flag = self.directory / 'sync-failure'
        session = self.session(LD_PRELOAD=self.preload_prefix + str(self.clock),
                               CPYMACS_TEST_FAIL_DIRSYNC_FLAG=str(flag))
        descriptors = Path(f'/proc/{session.proc.pid}/fd')
        if not descriptors.exists():
            self.skipTest('requires procfs')
        session.set('one')
        count = len(list(descriptors.iterdir()))
        for i in range(30):
            session.set(f'edit {i}')
            flag.touch()
            session.command('recovery-checkpoint', expected=False)
            flag.unlink()
            session.command('recovery-checkpoint')
        self.assertEqual(len(list(descriptors.iterdir())), count)
        session.request('save', path=str(self.directory / 'saved'))
        self.assertLess(len(list(descriptors.iterdir())), count)
        self.assertEqual(self.checkpoints(), [])

    def test_an_oversized_buffer_label_does_not_make_recovery_unreadable(self):
        session = self.session()
        name = '日' * 30000
        session.command('switch-to-buffer', name)
        session.set('exact content')
        checkpoint = self.checkpoints()[0]
        output = self.directory / 'recovered'
        self.tool('--extract', checkpoint, '--output', output)
        self.assertEqual(output.read_bytes(), b'exact content')
        records = json.loads(self.tool('--list', '--directory', self.recovery).stdout)
        self.assertTrue(records[0]['name_truncated'])
        self.assertTrue(name.startswith(records[0]['name']))

    def test_malformed_metadata_does_not_hide_other_recoverable_files(self):
        session = self.session()
        session.set('ready')
        header, content = self.payload(self.checkpoints()[0])
        invalid = [dict(header, path='\ud800'), dict(header, name='\udc80'),
                   dict(header, path='a\x00b'), dict(header, format=True),
                   dict(header, created_unix=float('nan'))]
        for number, data in enumerate(invalid):
            snapshot = self.recovery / f'session-bad-{number}.cpr'
            snapshot.write_bytes(MAGIC + json.dumps(data).encode() + b'\n' + content)
        records = json.loads(self.tool('--list', '--directory', self.recovery, code=1).stdout)
        self.assertEqual(len(records), len(invalid) + 1)
        self.assertEqual(sum(record['verified'] for record in records), 1)

    def test_explicit_kill_buffer_removes_only_its_checkpoint(self):
        session = self.session()
        session.command('switch-to-buffer', 'discard')
        session.set('discard me')
        session.command('switch-to-buffer', 'keep')
        session.set('keep me')
        self.assertEqual(len(self.checkpoints()), 2)
        session.command('kill-buffer', 'discard')
        session.keys('y', 'e', 's', 'RET')
        self.assertEqual([self.payload(p)[1] for p in self.checkpoints()], [b'keep me'])

    def test_concurrent_sessions_do_not_delete_each_others_checkpoints(self):
        first = self.session()
        second = self.session()
        first.set('first process')
        second.set('second process')
        self.assertEqual(len(self.checkpoints()), 2)
        first.request('quit', force=True)
        self.close(first)
        self.assertEqual([self.payload(p)[1] for p in self.checkpoints()], [b'second process'])

    def test_bom_mixed_newlines_and_unicode_roundtrip_through_extractor(self):
        original = b'\xef\xbb\xbf' + '日e\u0301\r\nA\rB\n\t  '.encode()
        path = self.directory / 'original.txt'
        path.write_bytes(original)
        session = self.session(path)
        session.keys('M->', '!')
        checkpoint = self.checkpoints()[0]
        output = self.directory / 'recovered.txt'
        self.tool('--extract', checkpoint, '--output', output)
        self.assertEqual(output.read_bytes(), original + b'!')
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        records = json.loads(self.tool('--list', '--directory', self.recovery).stdout)
        self.assertTrue(records[0]['verified'])
        self.assertEqual(records[0]['snapshot'], str(checkpoint))

    def test_extractor_refuses_corruption_existing_output_and_original_path(self):
        path = self.directory / 'original.txt'
        path.write_bytes(b'original')
        session = self.session(path)
        session.set('unsaved')
        checkpoint = self.checkpoints()[0]
        self.tool('--extract', checkpoint, '--output', path, code=1)
        existing = self.directory / 'existing'
        existing.write_bytes(b'keep')
        self.tool('--extract', checkpoint, '--output', existing, code=1)
        self.assertEqual(existing.read_bytes(), b'keep')
        corrupt = self.directory / 'corrupt.cpr'
        data = checkpoint.read_bytes()
        corrupt.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        output = self.directory / 'not-created'
        result = self.tool('--extract', corrupt, '--output', output, code=1)
        self.assertIn('SHA-256', result.stderr)
        self.assertFalse(output.exists())
        self.assertEqual(path.read_bytes(), b'original')
        path.unlink()
        self.tool('--extract', checkpoint, '--output', path, code=1)
        self.assertFalse(path.exists())

    def test_disabled_recovery_creates_no_files(self):
        session = self.session(CPYMACS_RECOVERY='0')
        session.set('do not checkpoint')
        response = session.command('recovery-checkpoint', expected=False)
        self.assertIn('CPYMACS_RECOVERY=0', response['error'])
        self.close(session)
        self.assertFalse(self.recovery.exists())

    def test_recovery_directory_accepts_trailing_slashes_without_following_links(self):
        session = self.session(CPYMACS_RECOVERY_DIR=str(self.recovery) + '///')
        session.set('draft with a normalized directory spelling')
        self.assertEqual(len(self.checkpoints()), 1)
        self.assertEqual(self.payload(self.checkpoints()[0])[1], b'draft with a normalized directory spelling')
        self.assertEqual(stat.S_IMODE(self.recovery.stat().st_mode), 0o700)

    def test_untrusted_directory_is_refused_and_warning_state_id_is_current(self):
        self.recovery.mkdir(parents=True, mode=0o755)
        self.recovery.chmod(0o755)
        session = self.session()
        response = session.request('insert', text='draft')
        self.assertIn('recovery_warning', response)
        self.assertIn('Recovery', response['state']['message'])
        token = session.state['state_id']
        session.request('insert', text=' more', expected_state_id=token)
        self.assertEqual(session.text(), 'draft more')
        self.assertEqual(self.checkpoints(), [])
        session.command('recovery-checkpoint', expected=False)

    def test_symlink_parent_and_relative_directory_are_refused(self):
        real = self.directory / 'real'
        real.mkdir()
        link = self.directory / 'link'
        link.symlink_to(real, target_is_directory=True)
        for directory in (str(link / 'recovery'), 'relative-recovery-directory'):
            with self.subTest(directory=directory):
                session = self.session(CPYMACS_RECOVERY_DIR=directory)
                session.set('draft')
                response = session.command('recovery-checkpoint', expected=False)
                self.assertIn('Recovery', response['error'])
        self.assertEqual(list(real.iterdir()), [])

    def test_failed_directory_sync_retries_even_for_revision_zero(self):
        if not self.clock.exists():
            self.skipTest('requires C compiler for fsync fault injection')
        self.recovery.mkdir(parents=True, mode=0o700)
        flag = self.directory / 'fail-directory-sync'
        flag.touch()
        original = self.directory / 'original.txt'
        original.write_bytes(b'original')
        session = self.session(original, LD_PRELOAD=self.preload_prefix + str(self.clock),
                               CPYMACS_TEST_FAIL_DIRSYNC_FLAG=str(flag))
        # Save As on a clean revision-0 buffer can commit before fsync fails.
        # Both that failure and the recovery dir-fsync fail leave it dirty.
        session.request('save', path=str(self.directory / 'copy.txt'), expected=False)
        checkpoint = self.checkpoints()[0]
        self.assertEqual(self.payload(checkpoint)[0]['revision'], 0)
        old_inode = checkpoint.stat().st_ino
        flag.unlink()
        session.command('recovery-checkpoint')
        self.assertNotEqual(checkpoint.stat().st_ino, old_inode)
        self.assertEqual(self.payload(checkpoint)[1], b'original')
        self.assertTrue(session.pane['modified'])

    def test_corrupted_checkpoint_write_is_rejected_before_install(self):
        if not self.clock.exists():
            self.skipTest('requires C compiler for write corruption injection')
        flag = self.directory / 'corrupt-checkpoint'
        flag.touch()
        path = self.directory / 'original.txt'
        path.write_bytes(b'original')
        session = self.session(path, LD_PRELOAD=self.preload_prefix + str(self.clock),
                               CPYMACS_TEST_CORRUPT_RECOVERY_FLAG=str(flag))
        response = session.request('insert', text='draft ')
        self.assertIn('recovery_warning', response)
        self.assertEqual(self.checkpoints(), [])
        self.assertEqual(path.read_bytes(), b'original')
        self.assertEqual(list(self.recovery.glob('.*.tmp')), [])
        flag.unlink()
        session.command('recovery-checkpoint')
        self.assertEqual(self.payload(self.checkpoints()[0])[1], b'draft original')

    def test_list_cannot_be_spoofed_by_reserved_metadata_keys(self):
        session = self.session()
        session.set('draft')
        checkpoint = self.checkpoints()[0]
        header, content = self.payload(checkpoint)
        header.update(snapshot='fake-path', verified=False)
        checkpoint.write_bytes(MAGIC + json.dumps(header).encode() + b'\n' + content)
        records = json.loads(self.tool('--list', '--directory', self.recovery).stdout)
        self.assertTrue(records[0]['verified'])
        self.assertEqual(records[0]['snapshot'], str(checkpoint))


if __name__ == '__main__':
    unittest.main()
