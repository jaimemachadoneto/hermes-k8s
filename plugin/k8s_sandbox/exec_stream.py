"""A local command that connects its stdin and stdout to a command in a sandbox pod.

Hermes runs the browser (CDP) and the screen (RFB) of a sandbox through "a long-lived process
inside the terminal backend with both stdio pipes open" (`tools/environments/streams.py`). The
environment gives this file as the start of that command (`exec_prefix`). It opens `pods/exec`
with stdin, in binary mode, and copies bytes both ways. At the end of the local input it closes
the stdin channel of the pod (protocol v5), so a remote relay sees the end too. Its exit code is
the exit code of the remote command.

Hermes starts it as a new process (`python <this file>`), so it imports nothing of the plugin.

    exec_stream.py --namespace NS --container NAME [--no-stdin] POD -- COMMAND...
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
from typing import Any, BinaryIO

STDIN, STDOUT, STDERR = 0, 1, 2
_CHUNK = 65536


def pump(
    socket: Any,
    stdin: BinaryIO,
    stdout: BinaryIO,
    *,
    stderr: BinaryIO | None = None,
    read_stdin: bool = True,
    poll: float = 0.1,
) -> int:
    """Copy stdin to the pod and the output of the pod to stdout until the command ends."""

    def feed() -> None:
        try:
            while True:
                data = stdin.read(_CHUNK)
                if not data:
                    break
                socket.write_stdin(data)
        except OSError, ValueError:
            pass
        finally:
            _close_stdin(socket)

    if read_stdin:
        threading.Thread(target=feed, name="exec-stream-stdin", daemon=True).start()
    else:
        _close_stdin(socket)

    def copy_out() -> None:
        for channel, target in ((STDOUT, stdout), (STDERR, stderr)):
            data = socket.read_channel(channel)
            if data and target is not None:
                target.write(data)
                target.flush()

    try:
        while socket.is_open():
            socket.update(timeout=poll)
            copy_out()
        copy_out()
    except BrokenPipeError:
        # The local reader went away (Hermes closed the stream). Stop the remote command too.
        pass
    finally:
        socket.close()
    code = socket.returncode
    return code if isinstance(code, int) else 1


def _close_stdin(socket: Any) -> None:
    try:
        socket.close_channel(STDIN)
    except Exception:
        pass


def _parse(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(prog="exec_stream.py", description=__doc__.splitlines()[0])
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--container", required=True)
    parser.add_argument("--no-stdin", action="store_true", help="read no local input")
    parser.add_argument("pod")
    if "--" in argv:
        split = argv.index("--")
        own, command = argv[:split], argv[split + 1 :]
    else:
        own, command = argv, []
    args = parser.parse_args(own)
    if not command:
        parser.error("no command after --")
    return args, command


def _open(args: argparse.Namespace, command: list[str]) -> Any:
    # The same account as the plugin: KUBECONFIG when it is set, else the account of the pod.
    from kubernetes import client, config
    from kubernetes.stream import stream

    configuration = client.Configuration()
    if os.environ.get("KUBECONFIG"):
        config.load_kube_config(
            config_file=os.environ["KUBECONFIG"], client_configuration=configuration
        )
    else:
        config.load_incluster_config(client_configuration=configuration)
    core = client.CoreV1Api(client.ApiClient(configuration))
    return stream(
        core.connect_get_namespaced_pod_exec,
        args.pod,
        args.namespace,
        container=args.container,
        command=command,
        stdin=True,
        stdout=True,
        stderr=True,
        tty=False,
        binary=True,
        _preload_content=False,
    )


def main(argv: list[str] | None = None) -> int:
    args, command = _parse(sys.argv[1:] if argv is None else argv)
    try:
        socket = _open(args, command)
    except Exception as error:
        print(f"exec_stream: cannot open the exec of pod {args.pod}: {error}", file=sys.stderr)
        return 1
    return pump(
        socket,
        sys.stdin.buffer.raw,
        sys.stdout.buffer,
        stderr=sys.stderr.buffer,
        read_stdin=not args.no_stdin,
    )


if __name__ == "__main__":
    sys.exit(main())
