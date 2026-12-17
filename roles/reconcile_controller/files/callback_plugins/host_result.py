"""Save one ad-hoc module result for the controller lease probe.

Ansible's tree callback and ``--tree`` option are removed in ansible-core 2.23.
"""
from __future__ import annotations

import os
from pathlib import Path

from ansible.plugins.callback import CallbackBase


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "host_result"
    CALLBACK_NEEDS_ENABLED = True

    def v2_runner_on_ok(self, result):
        self._write(result)

    def v2_runner_on_failed(self, result, ignore_errors=False):
        self._write(result)

    def v2_runner_on_unreachable(self, result):
        self._write(result)

    def _write(self, result):
        Path(os.environ["AIHOST_HOST_RESULT"]).write_bytes(self._dump_results(result.result).encode())
