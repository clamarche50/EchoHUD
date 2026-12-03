import subprocess
import sys
import textwrap


def test_parent_watch_leaves_stdin_available_to_native_imports() -> None:
    # Keep the parent pipe open exactly as the Tauri launcher does.
    script = textwrap.dedent("""
        import os
        import sys
        import time
        from echo_backend import desktop_runtime

        def probe(config, owned):
            time.sleep(0.2)
            os.isatty(sys.stdin.fileno())
            import numpy
            assert numpy.zeros(1).size == 1
            raise SystemExit(0)

        desktop_runtime.prepare = probe
        desktop_runtime.load_config = lambda: None
        desktop_runtime.main()
    """)
    with subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE) as child:
        try:
            assert child.wait(timeout=10) == 0
        finally:
            if child.poll() is None:
                child.kill()
