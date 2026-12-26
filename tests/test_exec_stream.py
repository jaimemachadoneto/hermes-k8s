"""Ticket 26: the exec stream that carries the browser (CDP) and the screen (RFB) of a sandbox."""

import io
import os
import subprocess
import sys

from k8s_sandbox import exec_stream
from k8s_sandbox.cluster import SUSPENDED
from k8s_sandbox.kubernetes_cluster import KubernetesCluster
from k8s_sandbox.provider import K8sSandboxProvider


class FakeSocket:
    """A stand-in for the pods/exec websocket: it echoes stdin to stdout, as `cat` does."""

    def __init__(self, *, code=0, extra=b""):
        self.stdin, self.closed_channels, self._out = [], [], [extra] if extra else []
        self._open, self._code, self.closed = True, code, False

    def is_open(self):
        return self._open

    def update(self, timeout=0):
        pass

    def read_channel(self, channel, timeout=0):
        if channel == 1 and self._out:
            return self._out.pop(0)
        return b""

    def write_stdin(self, data):
        self.stdin.append(data)
        self._out.append(data)

    def close_channel(self, channel):
        self.closed_channels.append(channel)
        self._open = False  # `cat` ends at the end of its input

    @property
    def returncode(self):
        return self._code

    def close(self):
        self.closed = True


def _pump(data, socket, **kw):
    r, w = os.pipe()
    os.write(w, data)
    os.close(w)
    out = io.BytesIO()
    code = exec_stream.pump(socket, os.fdopen(r, "rb", buffering=0), out, **kw)
    return code, out.getvalue()


def test_the_stream_carries_binary_bytes_both_ways():
    # RFB and CDP are binary: every byte value must pass unchanged, with no text decoding.
    data = bytes(range(256)) * 4
    socket = FakeSocket()

    code, out = _pump(data, socket)

    assert b"".join(socket.stdin) == data
    assert out == data
    assert code == 0


def test_the_end_of_the_input_closes_the_stdin_channel():
    # Without the close, a remote relay waits for more input and the stream never ends.
    socket = FakeSocket()

    _pump(b"x", socket)

    assert socket.closed_channels == [0]


def test_the_exit_code_of_the_remote_command_is_the_exit_code_of_the_stream():
    code, _ = _pump(b"", FakeSocket(code=3))

    assert code == 3


def test_with_no_stdin_the_stream_reads_no_local_input():
    # A probe (`run_in` with no input) must not read the stdin of the Hermes process.
    socket = FakeSocket(extra=b"out")

    code, out = _pump(b"must not be read", socket, read_stdin=False)

    assert socket.stdin == [] and socket.closed_channels == [0]
    assert out == b"out"


def test_the_real_cluster_gives_a_prefix_that_runs_the_helper_for_the_pod():
    cluster = KubernetesCluster(custom=None, core=None, open_exec=None)

    prefix = cluster.stream_prefix("hermes-a", interactive=True)

    assert prefix[0] == sys.executable
    assert os.path.isfile(prefix[1]) and prefix[1].endswith("exec_stream.py")
    # Not `-I`: the Hermes wrapper sets PYTHONPATH, and the helper needs it for `kubernetes`.
    assert "-I" not in prefix
    assert prefix[-2:] == ["hermes-a", "--"]
    assert "--no-stdin" not in prefix
    assert "--no-stdin" in cluster.stream_prefix("hermes-a", interactive=False)


def test_the_helper_runs_as_a_script_with_no_package_on_the_path(tmp_path):
    # Hermes starts the prefix as a new process: `python <file>` must import with no sys.path setup.
    prefix = KubernetesCluster(custom=None, core=None, open_exec=None).stream_prefix(
        "hermes-a", interactive=True
    )

    result = subprocess.run(
        [prefix[0], prefix[1], "--help"], capture_output=True, text=True, cwd=tmp_path
    )

    assert result.returncode == 0, result.stderr
    assert "--container" in result.stdout


def test_the_provider_tells_hermes_that_it_can_stream():
    assert K8sSandboxProvider.supports_streams is True


def test_a_stream_through_hermes_reaches_the_sandbox(make_env, cluster):
    # Seam 1: the streams module of Hermes, with the prefix of the environment, runs `cat` in the
    # sandbox and gets the bytes back. This is the path of the DevTools forward and the RFB relay.
    from tools.environments import streams

    env = make_env("a")
    proc = streams.open_stream(env, ["cat"])
    out, _ = proc.communicate(b"\x00\xffhello", timeout=30)

    assert out == b"\x00\xffhello"
    assert proc.returncode == 0


def test_a_short_command_through_hermes_runs_in_the_sandbox(make_env, cluster):
    from tools.environments import streams

    env = make_env("a")
    (cluster.sandboxes[env.sandbox_name].directory / "marker").write_text("in the sandbox")

    result = streams.run_in(env, ["cat", "marker"])

    assert result.stdout == b"in the sandbox"


def test_the_stream_resumes_a_suspended_sandbox_first(make_env, cluster):
    # A stream opens with no exec of the environment, so it must resume the sandbox itself.
    from tools.environments import streams

    env = make_env("a")
    cluster.set_operating_mode(env.sandbox_name, SUSPENDED)

    result = streams.run_in(env, ["echo", "back"])

    assert result.stdout.strip() == b"back"
