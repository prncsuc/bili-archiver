"""Cooperative task pipelines with independent network lanes and a local-work lane.

A waiting pipeline owns no thread or download slot. A local stage releases the
platform slot before it runs. Limits are read at dispatch time, so settings changes
never interrupt an already-running stage.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from .platforms import platform_of


PLATFORMS = ('bili', 'youtube','twitter','tiktok','douyin')


def limits(settings):
    legacy = settings.get('concurrency', 2)
    return {site: max(1, min(4, int(settings.get('concurrency_'+site, legacy if site in ('bili','youtube') else 1)))) for site in PLATFORMS} | {
        'local': max(1, min(2, int(settings.get('concurrency_local', 1))))}


@dataclass
class Stage:
    lane: str
    label: str
    fn: object


@dataclass
class LocalWork:
    fn: object
    label: str = '本地处理'


@dataclass
class ClaimFolder:
    path: str


class PipelineScheduler:
    """The coordinator alone mutates queues/contexts; workers only execute stage.fn."""
    def __init__(self, settings, cancelled, phase, finished, cancel_error, local_budget=None):
        self.settings, self.cancelled = settings, cancelled
        self.phase, self.finished, self.cancel_error = phase, finished, cancel_error
        self.pools = {lane: ThreadPoolExecutor(max_workers=2 if lane in ('local','prepare') else 4,
                                             thread_name_prefix=lane) for lane in (*PLATFORMS, 'local','prepare')}
        self.queues = {lane: deque() for lane in self.pools}
        self.tasks, self.running, self.claims = {}, {}, {}
        self.closing=False
        self.local_budget = local_budget

    def add(self, tid, platform, plan):
        self.tasks[tid] = {'platform': platform, 'plan': plan, 'stage': None, 'folder': None}
        self._advance(tid)

    def count(self, platform):
        return sum(t['platform'] == platform for t in self.tasks.values())

    def _complete(self, tid, error=None):
        t = self.tasks.pop(tid)
        # A retry keeps the same task ID. Remove stale queue entries before the ID
        # can be admitted again, otherwise a cancelled local step could run twice.
        for queue in self.queues.values():
            try:queue.remove(tid)
            except ValueError:pass
        try:
            t['plan'].close()  # releases a YouTube proxy lease even on cancellation while queued
        except Exception as close_error:
            error = error or close_error
        if t['folder'] and self.claims.get(t['folder']) == tid:
            del self.claims[t['folder']]
        self.finished(tid, error)

    def _advance(self, tid, value=None, error=None):
        t = self.tasks[tid]
        try:
            # Deliver the stage value first so its owner can enter try/finally
            # (notably a freshly acquired Ninja lease), then cancel before dispatch.
            item = t['plan'].throw(error) if error else t['plan'].send(value)
            if self.closing or self.cancelled(tid):
                raise self.cancel_error()
            if not isinstance(item, (Stage, ClaimFolder)):
                raise TypeError('Invalid pipeline stage')
            t['stage'] = item
            if isinstance(item, Stage):
                if item.lane not in self.queues:
                    raise ValueError('Unknown stage lane')
                self.queues[item.lane].append(tid)
                self.phase(tid, {'local':'waiting_local','prepare':'preparing'}.get(item.lane,'waiting_download'), item.label)
            else:
                self.phase(tid, 'waiting_folder', '等待同一视频目录')
        except StopIteration:
            self._complete(tid,self.cancel_error() if self.closing else None)
        except Exception as exc:
            self._complete(tid, exc)

    def tick(self):
        for future, (tid, lane) in list(self.running.items()):
            if not future.done():
                continue
            del self.running[future]
            if lane == 'local' and self.local_budget:
                self.local_budget.leave_local()
            try:
                value = future.result()
            except Exception as error:
                self._advance(tid, error=error)
            else:
                self._advance(tid, value)
        busy_ids = {tid for tid, _ in self.running.values()}
        for tid, t in list(self.tasks.items()):
            if tid in busy_ids:
                continue
            if self.cancelled(tid):
                self._complete(tid, self.cancel_error())
                continue
            item = t['stage']
            if isinstance(item, ClaimFolder) and item.path not in self.claims:
                self.claims[item.path] = tid
                t['folder'] = item.path
                self._advance(tid)
        caps = limits(self.settings)
        caps['prepare']=2
        for lane, queue in self.queues.items():
            active = sum(l == lane for _, l in self.running.values())
            while queue and active < caps[lane]:
                tid = queue.popleft()
                if tid not in self.tasks:
                    continue
                if self.cancelled(tid):
                    self._complete(tid, self.cancel_error())
                    continue
                stage = self.tasks[tid]['stage']
                if lane == 'local' and self.local_budget and not self.local_budget.enter_local():
                    queue.appendleft(tid)
                    break
                self.phase(tid, {'local':'processing','prepare':'preparing'}.get(lane,'downloading'), stage.label)
                self.running[self.pools[lane].submit(stage.fn)] = (tid, lane)
                active += 1

    def snapshot(self):
        caps = limits(self.settings)
        caps['prepare']=2
        out = {lane: {'active': sum(l == lane for _, l in list(self.running.values())),
                      'waiting': sum(tid in self.tasks for tid in list(queue)), 'limit': caps[lane]}
               for lane, queue in self.queues.items()}
        return {'platforms': {s: out[s] for s in PLATFORMS}, 'local': out['local'],
                'preparing':out['prepare'],
                'waiting_folder': sum(isinstance(t['stage'], ClaimFolder) for t in list(self.tasks.values())),
                'active': sum(out[s]['active'] for s in PLATFORMS),
                'limit': sum(caps[s] for s in PLATFORMS)}

    def close(self):
        self.closing=True
        for pool in self.pools.values():
            pool.shutdown(wait=True)
        # Deliver outstanding values once: a resolver may have acquired a lease
        # that only its continuation knows how to release.
        for future,(tid,lane) in list(self.running.items()):
            del self.running[future]
            if lane == 'local' and self.local_budget:
                self.local_budget.leave_local()
            if tid not in self.tasks:continue
            try:value=future.result()
            except Exception as error:self._advance(tid,error=error)
            else:self._advance(tid,value)
        for tid in list(self.tasks):
            self._complete(tid, self.cancel_error())


def run_inline(plan):
    """Run the same pipeline synchronously for isolated tests/one-off scripts."""
    value, error = None, None
    try:
        while True:
            try:
                item = plan.throw(error) if error else plan.send(value)
            except StopIteration as done:
                return done.value
            value, error = None, None
            if isinstance(item, ClaimFolder):
                continue
            try:
                value = item.fn()
            except Exception as exc:
                error = exc
    finally:
        plan.close()
