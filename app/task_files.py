"""Remove a finished task's own archive directory, never a storage root or shared archive."""
import os
from pathlib import Path
import shutil
import stat


class TaskFilesError(ValueError):
    pass


def remove_task_files(task, tasks, settings, legacy_root, data_dir):
    """Called with the store lock held; a failure must leave the task record intact."""
    def folder(value):
        path = Path(value)
        return path if path.is_absolute() else Path(legacy_root) / path

    if not task.get('folder'):
        return
    target = folder(task['folder'])
    real = target.resolve()
    roots = [Path(r).resolve() for r in settings.roots]
    if not any(r in real.parents for r in roots):
        raise TaskFilesError('不能删除存储根目录或允许范围外的目录；可选择仅移除记录')
    protected = [*roots, Path(legacy_root).resolve(), settings.download_dir().resolve(),
                 Path(settings.default_dir).resolve(), Path(data_dir).resolve()]
    if any(real == p or real in p.parents for p in protected):
        raise TaskFilesError('该目录包含存储位置或应用数据，不能删除；可选择仅移除记录')
    if any(p.is_symlink() for p in (target, *target.parents)):
        raise TaskFilesError('任务目录包含符号链接，不能自动删除；可选择仅移除记录')
    for other in tasks:
        if other['id'] == task['id']:
            continue
        # A running pipeline may still be choosing a new folder (or reusing an
        # old folder field). Refuse while any filesystem stage could be writing.
        if other['status'] in ('running', 'cancelling'):
            raise TaskFilesError('有任务正在处理，请等待处理结束后再删除文件，或仅移除记录')
        if not other.get('folder'):
            continue
        shared = folder(other['folder']).resolve()
        if real == shared or real in shared.parents or shared in real.parents:
            raise TaskFilesError('其他任务也使用此目录或其子目录，不能删除文件；可选择仅移除记录')
    try:
        info = target.stat()
    except FileNotFoundError:
        return  # Files may already have been removed outside the app.
    if not stat.S_ISDIR(info.st_mode) or target.is_mount():
        raise TaskFilesError('任务路径不是普通文件夹，不能自动删除；可选择仅移除记录')
    for base, dirs, _ in os.walk(target, followlinks=False):
        if any((Path(base) / name).is_mount() for name in dirs):
            raise TaskFilesError('任务目录包含挂载点，不能自动删除；可选择仅移除记录')
    # rmtree does not follow symlinks inside the task directory.
    shutil.rmtree(target)
