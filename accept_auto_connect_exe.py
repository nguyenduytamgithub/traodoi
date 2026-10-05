"""Check the installer-generated global command against a compiled isolated runtime."""
import argparse
import json
from pathlib import Path
import shlex
import subprocess
import tempfile

from install import CommandSpec, _codex_block_command
from traodoi_bridge import RuntimePaths, bind_session, bound_channel, touch_app


def check(exe, root):
    paths = RuntimePaths(root / 'bus')
    project, unrelated = root / 'Project có dấu', root / 'Không dùng TraoDoi'
    project.mkdir()
    unrelated.mkdir()
    block = _codex_block_command(CommandSpec(exe, (), paths.home))
    line = next(line.strip('`') for line in block.splitlines()
                if line.startswith('`') and ' join --as codex ' in line)

    def run(cwd, flag=None):
        argv = shlex.split(line.replace('<current cwd>', str(cwd))
                           .replace('<CODEX_THREAD_ID>', 'new'))
        if flag:
            argv[-1] = flag
        result = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8',
                                timeout=15, cwd=cwd, creationflags=subprocess.CREATE_NO_WINDOW)
        return result.returncode, result.stdout + result.stderr

    def snapshot():
        return {str(p.relative_to(paths.home)): p.read_bytes()
                for p in paths.home.rglob('*') if p.is_file()}

    assert run(unrelated) == (0, '')
    assert not paths.home.exists()
    touch_app(paths, project, '')
    bind_session(paths, 'codex', project, 'old')
    before = snapshot()
    assert run(unrelated) == (0, '')
    assert before == snapshot()
    code, text = run(project)
    assert code == 0 and 'TRAODOI_CONNECTION=' in text, (code, text)
    assert bound_channel(paths, 'codex', project, 'new') == ''
    assert bound_channel(paths, 'codex', project, 'old') is None
    touch_app(paths, project, '', now=1)
    before = snapshot()
    assert run(project) == (0, '')
    assert before == snapshot()
    code, text = run(project, '--bind')
    assert code == 2 and 'heartbeat_stale' in text, (code, text)
    app = paths.app_file(project)
    app.write_text('{private fixture', encoding='utf-8')
    code, text = run(project)
    assert code == 2 and 'JSONDecodeError' in text and 'private fixture' not in text
    manifest = json.loads((exe.parent / 'runtime-manifest.json').read_text(encoding='utf-8'))
    return dict(version=manifest['version'], build_id=manifest['build_id'], passed=True,
                cases=['absent-no-home', 'unrelated-no-change', 'greeting-takeover',
                       'stale-auto-quiet', 'explicit-error', 'corrupt-state-error'],
                limit='Actual compiled CLI and generated template, disposable home; not live AI behaviour.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='td-auto-scope-') as temporary:
        result = check(args.exe.resolve(), Path(temporary))
    text = json.dumps(result, indent=2)
    args.report.write_text(text + '\n', encoding='utf-8')
    print(text)


if __name__ == '__main__':
    main()
