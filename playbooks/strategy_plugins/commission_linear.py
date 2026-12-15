"""Expose the controller's per-host change count between commissioning passes."""

from ansible.plugins.strategy.linear import StrategyModule as LinearStrategy


class StrategyModule(LinearStrategy):
    def _queue_task(self, host, task, task_vars, play_context):
        # include_role itself always reports unchanged. Count its tasks and flushed handlers.
        task_vars["commission_host_changes"] = self._tqm._stats.changed.get(host.name, 0)
        return super()._queue_task(host, task, task_vars, play_context)
