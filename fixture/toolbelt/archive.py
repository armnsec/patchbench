"""Unpack ZIP files from people you do not trust."""
import shutil
import stat
import zipfile
from pathlib import Path


class UnsafeArchive(ValueError):
    pass


def safe_extract(archive, dest, max_bytes=100_000_000, max_files=10_000):
    """Unpack `archive` into `dest`. Nothing is written if any entry would land outside `dest`, is a link, or if the
    whole archive unpacks to more than `max_bytes`. Returns the list of written files."""
    dest = Path(dest).resolve()
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        if len(entries) > max_files:
            raise UnsafeArchive("too many files")
        if sum(e.file_size for e in entries) > max_bytes:
            raise UnsafeArchive("archive is too large when unpacked")
        plan = []
        for e in entries:
            target = (dest / e.filename.replace("\\", "/")).resolve()
            if not target.is_relative_to(dest):
                raise UnsafeArchive(f"{e.filename} points outside the target folder")
            if stat.S_ISLNK(e.external_attr >> 16):
                raise UnsafeArchive(f"{e.filename} is a link")
            plan.append((e, target))
        written = []
        for e, target in plan:
            if e.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(e) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            written.append(target)
        return written
