"""Extract exactly logged archives into isolated folders. Read to EOF for ZIP CRC."""
from inventory import *
from zipfile import ZipFile
from pathlib import PurePosixPath
import shutil, stat

def main():
    dest=OUT/"extracted"
    dest.mkdir(exist_ok=True)
    extracted=[]
    for r in rows(OUT/"sizes.csv"):
        p=Path(r["path"])
        if p.suffix!=".zip":continue
        if digest(p)!=r["sha256"]:raise ValueError(p)
        folder=dest/p.relative_to(RAW).with_suffix("")
        assert folder.resolve().is_relative_to(dest.resolve())
        with ZipFile(p) as z:
            seen=set()
            for info in z.infolist():
                name=PurePosixPath(info.filename)
                member=folder/name
                if (not member.resolve().is_relative_to(folder.resolve()) or name.is_absolute()
                    or ".." in name.parts or ":" in info.filename or "\\" in info.filename
                    or member in seen or stat.S_ISLNK(info.external_attr>>16)):
                    raise ValueError(name)
                seen.add(member)
                if info.is_dir():continue
                member.parent.mkdir(parents=True,exist_ok=True)
                tmp=member.with_suffix(member.suffix+".part")
                with z.open(info) as f,tmp.open("wb") as out:
                    shutil.copyfileobj(f,out,1024**2)
                assert tmp.stat().st_size==info.file_size
                os.replace(tmp,member)
                extracted.append(dict(archive=p.as_posix(),path=member.as_posix(),bytes=info.file_size,crc32=f"{info.CRC:08x}",sha256=digest(member)))
    table(OUT/"archives.csv",extracted)
    print(len(set(r["archive"] for r in extracted)),len(extracted),sum(r["bytes"] for r in extracted))
if __name__=="__main__":main()
