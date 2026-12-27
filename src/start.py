"""一键启动: 等级检测 + 推荐计算 + 屏幕面板 + 状态识别, 四个进程一起看着, 挂了自动重启。

用法:
  双击根目录的 启动助手.bat    (等价于 pythonw mvp/vision/start.py)
  python start.py --stop      停止 (等价于在 out 目录建一个 STOP 文件)

后台监督选卡识别、推荐、面板和对局状态进程。日志写入 out/assistant.log。
"""
import os
import json
import subprocess
import sys
import time
from perf_runtime import configure_threads
configure_threads()

for _s in (sys.stdout, sys.stderr):      # pythonw 下 stdout 是 None, 不能直接 reconfigure
    if _s is not None:
        try:
            _s.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError):
            pass
HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.environ.get('LOL_PROBE') or os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Temp', 'lol-probe')
OUT = os.path.join(PROBE, 'out')
STOP, LOG = os.path.join(OUT, 'STOP'), os.path.join(OUT, 'assistant.log')
LOCK = os.path.join(OUT, 'assistant.pid')
HEALTH = os.path.join(OUT, 'assistant-health.json')
CREATE_NO_WINDOW = 0x08000000
sys.path.insert(0, HERE)

from launch import running_assistant  # noqa: E402


def say(msg):
    """pythonw 下没有 stdout, print 会抛 AttributeError; 所有输出都走这里。"""
    for s in (sys.stdout, sys.__stdout__):
        if s is None:
            continue
        try:
            print(msg, file=s, flush=True)
            return
        except (AttributeError, OSError, ValueError):
            continue


def log(msg):
    line = f'[{time.strftime("%F %T")}] {msg}'
    say(line)
    try:
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except OSError:
        pass


def running_instance():
    return running_assistant(LOCK)


def write_health(procs, state='running'):
    """Atomic status consumed by the visible desktop controller."""
    try:
        data = {'pid': os.getpid(), 'wall': time.time(), 'state': state,
                'workers': [{'name': name, 'pid': p.pid, 'alive': p.poll() is None}
                            for name, p in procs.items()]}
        temp = HEALTH + '.tmp'
        with open(temp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(temp, HEALTH)
    except OSError:
        pass


def main():
    if '--stop' in sys.argv:
        try:
            open(STOP, 'w').close()
        except OSError as error:
            say(f'无法写入停止标记：{error}')
            return 1
        say('已让助手停止 (out/STOP), 几秒内会全部退出')
        return 0
    os.makedirs(OUT, exist_ok=True)
    # Serialize the PID check and keep the guard until every worker has exited.
    # Windows drops the lock when this handle closes, including after a crash.
    import msvcrt
    with open(LOCK + '.guard', 'a+b') as guard:
        guard.seek(0)
        try:
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            say(f'助手进程锁正被占用或无法访问，已取消本次启动：{error}')
            return 1
        try:
            old = running_instance()
        except OSError as error:
            log(f'无法确认上一个助手的进程身份，已取消本次启动：{error}')
            return 1
        if old:
            say(f'助手已经在运行 (进程 {old})。要停止: python start.py --stop')
            return 0
        return _run()


def _spawn(name, cmd, feed_env):
    # The diagnostic file is optional. Never redirect to a console or a
    # pipe nobody drains, and never retry Popen just because close failed.
    try:
        sink = open(os.path.join(OUT, f'{name}-err.log'), 'ab', buffering=0)
    except OSError as error:
        log(f'{name} 错误日志不可写，转为静默运行：{error}')
        sink = subprocess.DEVNULL
    try:
        return subprocess.Popen(cmd, creationflags=CREATE_NO_WINDOW, cwd=HERE,
                                env=feed_env if name != '面板' else None,
                                stdin=subprocess.DEVNULL, stdout=sink, stderr=sink)
    finally:
        if sink != subprocess.DEVNULL:
            try:
                sink.close()
            except OSError:
                pass


def _stop_workers(procs):
    write_health(procs, 'stopping')
    try:
        open(STOP, 'w').close()
    except OSError as error:
        log(f'无法写入停止标记，直接关闭子进程：{error}')
    for name, p in procs.items():
        try:
            if p.poll() is None:
                p.terminate()
        except OSError as error:
            log(f'{name} 结束请求失败：{error}')

    # The desktop waits five seconds for the supervisor. Share each deadline
    # across all owned processes, including workers which deny termination.
    pending = procs
    for escalate, budget in ((True, 3.), (False, 1.)):
        deadline = time.monotonic() + budget
        remaining = {}
        for name, p in pending.items():
            try:
                p.wait(timeout=max(0., deadline-time.monotonic()))
            except (subprocess.TimeoutExpired, OSError):
                remaining[name] = p
        pending = remaining
        if not pending:
            break
        if escalate:
            for name, p in pending.items():
                try:
                    p.kill()
                except OSError as error:
                    log(f'{name} 强制结束失败：{error}')
    write_health(procs, 'stopping' if pending else 'stopped')
    log('助手已停止' if not pending else '未确认退出：' + '、'.join(pending))


def _run():
    # Readers can attach before the first append. Prepare empty journals
    # when possible, but leave recovery to the individual writers on failure.
    for name in ('slot-log.jsonl', 'advice.jsonl', 'states.jsonl'):
        p = os.path.join(OUT, name)
        if not os.path.exists(p):
            try:
                open(p, 'a', encoding='utf-8').close()
            except OSError as error:
                log(f'{name} 暂时无法创建，等待对应进程重试：{error}')
    if os.path.exists(STOP):
        os.remove(STOP)               # 上次的停止文件会立刻把新进程停掉, 先清掉
    with open(LOCK + '.tmp', 'w', encoding='ascii') as stream:
        stream.write(str(os.getpid()))
    os.replace(LOCK + '.tmp', LOCK)
    log('助手启动')

    # Keep the same channel for worker restarts, never across desktop runs.
    import live_feed
    feed_env = dict(os.environ, **{live_feed.ENV: os.urandom(16).hex()})
    jobs = [
        ('检测', [sys.executable, os.path.join(HERE, 'watch_slots.py')]),
        ('推荐', [sys.executable, os.path.join(HERE, 'live_advisor.py')]),
        ('面板', [sys.executable, os.path.join(HERE, 'overlay.py')]),
        ('状态', [sys.executable, os.path.join(HERE, 'game_states.py'), '--out', os.path.join(OUT, 'states.jsonl')]),
    ]
    procs = {}
    started, retry_at, delays = {}, {}, {}

    def defer(name, reason, initial):
        delay = min(8., max(initial, 2. * delays.get(name, 0.)))
        delays[name] = delay
        retry_at[name] = time.monotonic() + delay
        log(f'{name} {reason}，{delay:g} 秒后重试')

    try:
        while not os.path.exists(STOP):
            for name, cmd in jobs:
                p = procs.get(name)
                if p is not None:
                    try:
                        code = p.poll()
                    except OSError:
                        continue  # Never replace a worker of unknown liveness.
                    if code is not None:
                        del procs[name]
                        if time.monotonic() - started.pop(name) >= 10.:
                            delays.pop(name, None)
                        defer(name, f'进程退出 (返回码 {code})', 1.)
                    continue
                if name in retry_at:
                    if time.monotonic() < retry_at[name]:
                        continue
                    del retry_at[name]
                if os.path.exists(STOP):
                    return 0  # finally still closes every child already started
                try:
                    procs[name] = _spawn(name, cmd, feed_env)
                except OSError as e:
                    defer(name, f'启动失败：{e}', 2.)
                else:
                    started[name] = time.monotonic()
                    log(f'{name} 已启动 (进程 {procs[name].pid})')
            write_health(procs)
            # Normal operation still polls every two seconds. Only a
            # pending restart can wake this loop earlier.
            wait = min(2., min(retry_at.values()) - time.monotonic()) if retry_at else 2.
            if wait > 0:
                time.sleep(wait)
    except KeyboardInterrupt:
        log('收到 Ctrl+C')
    finally:
        try:
            _stop_workers(procs)
        finally:
            try:
                os.remove(LOCK)
            except OSError:
                pass
    return 0


if __name__ == '__main__':
    sys.exit(main())


