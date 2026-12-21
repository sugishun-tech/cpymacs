#!/usr/bin/env python3
"""Install, move the prefix, and smoke-test installed cpymacs and its tools.

Usage:
  python tests/check_installation.py --build build --cmake cmake \
      --stage /tmp/cpymacs-install-stage --relocated /tmp/cpymacs-relocated \
      --report /tmp/cpymacs-install-smoke.json

Both prefixes must be new paths. The script never removes an existing install.
Runtime children use a conventional PATH and no Python/loader/cpymacs overrides.
The embedded Python runtime and shared-library dependencies must remain installed;
this checks install-prefix relocation, not a standalone binary distribution.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.search(r"^project\(cpymacs\s+VERSION\s+(\S+)", (ROOT / "CMakeLists.txt").read_text(), re.M)[1]
STANDARD_PATH = '/usr/local/bin:/usr/bin:/bin'


def clean_environment() -> tuple[dict[str, str], list[str]]:
    environment = dict(os.environ)
    removed = []
    for name in list(environment):
        if (name.startswith(('PYTHON', 'CPYMACS_', 'DYLD_')) or
                name in {'LD_LIBRARY_PATH', 'LD_PRELOAD', 'VIRTUAL_ENV', 'CONDA_PREFIX', 'CONDA_DEFAULT_ENV'}):
            removed.append(name)
            del environment[name]
    environment.update(PATH=STANDARD_PATH, LANG='C.UTF-8', LC_ALL='C.UTF-8', TERM='xterm-256color')
    return environment, sorted(removed)


class Backend:
    def __init__(self, binary: Path, environment: dict[str, str], directory: Path,
                 *arguments: str | Path):
        self.errors = tempfile.TemporaryFile()
        self.proc = subprocess.Popen([str(binary), '--batch', '--no-user-config', *map(str, arguments)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self.errors, cwd=directory, env=environment)
        self.state = None
        self.hello = self.request('hello', rows=12, cols=120)

    def request(self, operation: str, *, expected=True, ascii=False, **fields):
        self.proc.stdin.write(json.dumps({'op': operation, **fields}, ensure_ascii=ascii).encode('utf-8') + b'\n')
        self.proc.stdin.flush()
        if not select.select([self.proc.stdout], [], [], 15)[0]:
            raise AssertionError(f'installed backend did not answer {operation}')
        line = self.proc.stdout.readline()
        if not line:
            self.errors.seek(0)
            raise AssertionError(f'installed backend terminated: {self.errors.read().decode(errors="replace")}')
        response = json.loads(line)
        if response.get('ok') is not expected:
            raise AssertionError(f'{operation}: {response}')
        if 'state' in response:
            self.state = response['state']
        return response

    @property
    def pane(self):
        return next(p for p in self.state['panes'] if p['active'])

    def close(self):
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            status = self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            raise AssertionError('installed backend did not stop after EOF')
        finally:
            self.proc.stdout.close()
        self.errors.seek(0)
        errors = self.errors.read().decode(errors='replace')
        self.errors.close()
        if status != 0 or errors:
            raise AssertionError(f'installed backend exit {status}: {errors}')

    def __enter__(self):
        return self

    def __exit__(self, kind, value, trace):
        self.close()


def verify_installation(binary: Path, prefix: Path, source: Path, report: dict):
    checks = report['checks']

    def check(name, condition, detail=None):
        record = {'check': name, 'passed': bool(condition)}
        if detail is not None:
            record['detail'] = detail
        checks.append(record)
        if not condition:
            raise AssertionError(name + (f': {detail}' if detail is not None else ''))

    environment, removed = clean_environment()
    report['runtime_environment'] = {'PATH': environment['PATH'], 'removed_overrides': removed,
                                     'CPYMACS_PYTHON_DIR': 'unset', 'PYTHONPATH': 'unset',
                                     'PYTHONHOME': 'unset', 'LD_LIBRARY_PATH': 'unset', 'LD_PRELOAD': 'unset',
                                     'user_configuration': 'disabled with --no-user-config'}
    version = subprocess.run([str(binary), '--version'], capture_output=True, text=True,
                             env=environment, cwd=prefix, timeout=15)
    check('relocated version without loader or Python overrides', version.returncode == 0 and version.stdout.strip() == f'cpymacs {VERSION}',
          {'stdout': version.stdout.strip(), 'stderr': version.stderr})
    help_text = subprocess.run([str(binary), '--help'], capture_output=True, text=True,
                               env=environment, cwd=prefix, timeout=15)
    check('help agrees with CMake', help_text.returncode == 0 and
          help_text.stdout.startswith(f'cpymacs {VERSION}\nUsage:') and '--safety' in help_text.stdout)
    doc = prefix / 'share' / 'doc' / 'cpymacs'
    for path in ('README.md', 'CHANGELOG.md', 'LICENSE', 'index.html', 'docs/index.html',
                 'docs/README.md', 'docs/UNICODE-LICENSE.txt', 'docs/safety.md', 'docs/configuration.md'):
        check(f'installed {path} matches the documentation layout', (doc / path).is_file())
    if shutil.which('ldd', path=environment['PATH']):
        libraries = subprocess.run(['ldd', str(binary)], capture_output=True, text=True,
                                   env=environment, timeout=15)
        check('shared libraries resolve without LD_LIBRARY_PATH', libraries.returncode == 0 and 'not found' not in libraries.stdout,
              libraries.stdout.strip().splitlines())
    tool_python = shutil.which('python3', path=environment['PATH'])
    check('standalone tools have a conventional Python interpreter', tool_python is not None, tool_python)
    tool_root = prefix / 'share' / 'cpymacs' / 'tools'
    recover = tool_root / 'recover.py'
    checker = tool_root / 'check_text_safety.py'
    check('installed recovery and checker resources exist',
          recover.is_file() and checker.is_file() and (tool_root / 'safety_ranges.json').is_file())

    with tempfile.TemporaryDirectory(prefix='cpymacs-installed-smoke-', dir=prefix.parent) as temporary:
        directory = Path(temporary)
        environment.update(HOME=str(directory), XDG_CONFIG_HOME=str(directory / 'config'),
                           XDG_STATE_HOME=str(directory / 'state'))
        with Backend(binary, environment, directory) as default:
            default.request('command', name='ediff-files')
            check('bundled Ediff starts without configuration', default.pane['mode'] == 'cpydiff-input-mode')
            default.request('command', name='ediff-quit')
            default.request('command', name='dired', argument=str(directory))
            check('bundled Dired opens a directory without configuration', default.pane['mode'] == 'dired-mode')
        for example in ('dotemacs.py', 'init.py'):
            path = prefix / 'share' / 'cpymacs' / 'examples' / example
            with Backend(binary, environment, directory, '--config', path) as configured:
                check(f'installed {example} loads', configured.hello['ok'])
                if example == 'init.py':
                    configured.request('key', key='<f5>')
                    check('example key binding inserts timestamp', configured.pane['point'] == 19)
        fast_directory = directory / 'fast'
        fast_directory.mkdir()
        fast_recovery = directory / 'fast-recovery'
        fast_environment = dict(environment, CPYMACS_RECOVERY_DIR=str(fast_recovery))
        probe = directory / 'python-provenance.json'
        config = directory / 'probe.py'
        config.write_text(
            'import json, sys, cpymacs\n'
            'from pathlib import Path\n'
            'from cpymacs_plugins import modes, python_mode, web_modes\n'
            'from cpymacs import api\n'
            'provenance = {"python_version": sys.version, "sys_prefix": sys.prefix,\n'
            '              "base_prefix": sys.base_prefix, "sys_path": list(sys.path),\n'
            '              "modules": {name: str(Path(module.__file__).resolve()) for name, module in\n'
            '                          (("cpymacs", cpymacs), ("modes", modes),\n'
            '                           ("python_mode", python_mode), ("web_modes", web_modes),\n'
            '                           ("cpydiff", sys.modules["cpydiff"]), ("dired", sys.modules["dired"]))}}\n'
            f'Path({str(probe)!r}).write_text(json.dumps(provenance, indent=2), encoding="utf-8")\n'
            'api.add_command("installed-api-probe", lambda editor: editor.status("installed Python callback executed"))\n',
            encoding='utf-8')
        original_body = '# 日本語 😀\r\nvalue = 1\r\n'.encode()
        original = b'\xef\xbb\xbf' + original_body
        fast_path = fast_directory / 'example.py'
        fast_path.write_bytes(original)
        appended = '# invisible \u200b and supplementary \U0001f680\rbare\nlast line  '
        with Backend(binary, fast_environment, directory, '--config', config, fast_path) as fast:
            check('installed default mode is fast', fast.hello.get('execution_mode') == 'fast' and
                  fast.state.get('execution_mode') == 'fast' and '[FAST]' in fast.pane['modeline'])
            check('Python configuration loads after prefix relocation', probe.is_file())
            provenance = json.loads(probe.read_text(encoding='utf-8'))
            report['python_provenance'] = provenance
            expected_python = (prefix / 'share' / 'cpymacs' / 'python').resolve()
            check('all app Python modules load from relocated prefix',
                  all(Path(path).is_relative_to(expected_python) for path in provenance['modules'].values()),
                  provenance['modules'])
            source_python = (source / 'python').resolve()
            check('source Python tree is absent from sys.path',
                  source_python not in {Path(path).resolve() for path in provenance['sys_path'] if path})
            check('installed bundled Python mode activates', fast.pane['mode'] == 'python-mode')
            fast.request('command', name='installed-api-probe')
            check('installed public Python API callback runs', fast.state['message'] == 'installed Python callback executed')
            fast.request('point', byte=len(original_body))
            fast.request('insert', text=appended, ascii=True)
            fast.request('save')
            expected_fast = original + appended.encode()
            check('fast preserves exact supplementary Unicode BOM and mixed EOL bytes', fast_path.read_bytes() == expected_fast,
                  {'bytes': len(expected_fast), 'sha256': hashlib.sha256(expected_fast).hexdigest()})
            fast.request('insert', text='unsaved fast draft')
        check('fast creates no backup directory', not (fast_directory / '.cpymacs-backups').exists())
        check('fast creates no recovery checkpoint even on dirty EOF', not fast_recovery.exists())
        check('fast EOF never writes the unsaved draft to the original', fast_path.read_bytes() == expected_fast)

        precedence = [([], 'safety', 'safety'), (['--fast'], 'safety', 'fast'),
                      (['--safety'], 'fast', 'safety'), (['--fast'], 'invalid', 'fast')]
        for arguments, configured, expected in precedence:
            selected = dict(environment, CPYMACS_MODE=configured,
                            CPYMACS_RECOVERY_DIR=str(directory / 'precedence-recovery'))
            with Backend(binary, selected, directory, *arguments) as session:
                check(f'installed mode precedence {configured} with {arguments or "no flag"}',
                      session.hello.get('execution_mode') == expected and session.state.get('execution_mode') == expected)

        safe_directory = directory / 'safety'
        safe_directory.mkdir()
        safe_recovery = directory / 'safety-recovery'
        safe_environment = dict(environment, CPYMACS_RECOVERY_DIR=str(safe_recovery))
        safe_path = safe_directory / 'document.txt'
        safe_original = b'original\r\n'
        safe_path.write_bytes(safe_original)
        inserted = 'review\u200b\r\n'
        saved = inserted.encode() + safe_original
        with Backend(binary, safe_environment, directory, '--safety', safe_path) as safety:
            check('installed explicit safety mode activates', safety.hello.get('execution_mode') == 'safety' and
                  '[SAFETY]' in safety.pane['modeline'])
            safety.request('insert', text=inserted)
            rejected = safety.request('save', expected=False)
            check('installed safety guard blocks save without changing the original',
                  'Save blocked' in rejected.get('error', '') and safe_path.read_bytes() == safe_original)
            safety.request('command', name='safety-check')
            safety.request('command', name='safety-approve')
            safety.request('save')
            check('installed explicit approval retains exact reviewed bytes', safe_path.read_bytes() == saved)
            backups = sorted((safe_directory / '.cpymacs-backups').glob('*.1'))
            check('installed safety mode stores the original backup', len(backups) == 1 and backups[0].read_bytes() == safe_original)
            check('successful installed save cleans recovery checkpoint', not list(safe_recovery.glob('session-*.cpr')))
            safety.request('point', byte=len(saved))
            safety.request('insert', text='draft 😀\r\n')
            safety.request('insert', text='latest unsaved tail')
            draft = saved + 'draft 😀\r\nlatest unsaved tail'.encode()
        check('safety EOF preserves original and leaves one checkpoint', safe_path.read_bytes() == saved and
              len(list(safe_recovery.glob('session-*.cpr'))) == 1)
        listed = subprocess.run([tool_python, str(recover), '--list', '--directory', str(safe_recovery)],
                                capture_output=True, text=True, cwd=directory, env=environment, timeout=15)
        check('installed recovery tool verifies checkpoint', listed.returncode == 0, listed.stderr)
        records = json.loads(listed.stdout)
        check('installed checkpoint carries correct metadata and digest', len(records) == 1 and records[0]['verified'] is True and
              records[0]['path'] == str(safe_path) and records[0]['sha256'] == hashlib.sha256(draft).hexdigest())
        checkpoint = records[0]['snapshot']
        recovered = directory / 'recovered-copy.txt'
        extracted = subprocess.run([tool_python, str(recover), '--extract', checkpoint, '--output', str(recovered)],
                                   capture_output=True, text=True, cwd=directory, env=environment, timeout=15)
        check('installed recovery tool extracts exact latest draft', extracted.returncode == 0 and recovered.read_bytes() == draft,
              {'bytes': len(draft), 'sha256': hashlib.sha256(draft).hexdigest(), 'stderr': extracted.stderr})
        refused = subprocess.run([tool_python, str(recover), '--extract', checkpoint, '--output', str(safe_path)],
                                 capture_output=True, text=True, cwd=directory, env=environment, timeout=15)
        check('installed recovery tool refuses the original path', refused.returncode == 1 and safe_path.read_bytes() == saved)
        checked = subprocess.run([tool_python, str(checker), '--json', str(recovered)],
                                 capture_output=True, text=True, cwd=directory, env=environment, timeout=15)
        findings = json.loads(checked.stdout)
        check('installed standalone checker loads its policy and detects U+200B', checked.returncode == 1 and
              findings.get('errors') == 0 and any(issue.get('codepoint') == 'U+200B'
              for entry in findings['files'] for issue in entry.get('findings', [])))
        clean = directory / 'clean.py'
        clean.write_text('value = 1\n', encoding='utf-8')
        checked = subprocess.run([tool_python, str(checker), '--syntax', '--json', str(clean)],
                                 capture_output=True, text=True, cwd=directory, env=environment, timeout=15)
        clean_report = json.loads(checked.stdout)
        check('installed standalone checker accepts clean Python syntax', checked.returncode == 0 and clean_report.get('findings') == 0)
        report['tool_python'] = tool_python
        report['checker_unicode_version'] = clean_report['unicode_version']


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--build', type=Path, default=ROOT / 'build')
    parser.add_argument('--cmake', default='cmake')
    parser.add_argument('--stage', type=Path, required=True)
    parser.add_argument('--relocated', type=Path, required=True)
    parser.add_argument('--report', type=Path, default=Path(f'install-smoke-{VERSION}.json'))
    args = parser.parse_args(argv)
    stage = args.stage.resolve()
    relocated = args.relocated.resolve()
    report = {'version': VERSION, 'scenario': 'fast-default-and-opt-in-safety',
              'recorded_utc': datetime.now(timezone.utc).isoformat(),
              'prefix_moved_after_install': False, 'stage_prefix': str(stage),
              'relocated_prefix': str(relocated), 'checks': [],
              'runtime': 'Embedded Python and shared-library dependencies remain installed; this validates prefix relocation, not a standalone binary distribution.'}
    started = time.monotonic()
    try:
        if stage == relocated or stage.exists() or relocated.exists():
            raise ValueError('stage and relocated must be different, nonexistent paths')
        stage.parent.mkdir(parents=True, exist_ok=True)
        relocated.parent.mkdir(parents=True, exist_ok=True)
        installed = subprocess.run([args.cmake, '--install', str(args.build.resolve()), '--prefix', str(stage)],
                                   capture_output=True, text=True, timeout=90)
        if installed.returncode:
            raise RuntimeError(installed.stdout + installed.stderr)
        report['checks'].append({'check': 'cmake installation succeeds', 'passed': True})
        stage.rename(relocated)
        report['prefix_moved_after_install'] = not stage.exists() and (relocated / 'bin' / 'cpymacs').is_file()
        if not report['prefix_moved_after_install']:
            raise AssertionError('installed prefix did not move')
        report['checks'].append({'check': 'install prefix moves before any runtime verification', 'passed': True})
        verify_installation(relocated / 'bin' / 'cpymacs', relocated, ROOT, report)
    except Exception as error:
        report['failure'] = f'{type(error).__name__}: {error}'
        if not report['checks'] or report['checks'][-1]['passed']:
            report['checks'].append({'check': 'installation smoke completed', 'passed': False, 'detail': str(error)})
    report['elapsed_seconds'] = round(time.monotonic() - started, 6)
    report['checks_passed'] = sum(record['passed'] for record in report['checks'])
    report['checks_failed'] = sum(not record['passed'] for record in report['checks'])
    report['passed'] = 'failure' not in report and report['checks_failed'] == 0
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'passed': report['passed'], 'checks_passed': report['checks_passed'],
                      'checks_failed': report['checks_failed'], 'report': str(args.report.resolve()),
                      'failure': report.get('failure')}))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
