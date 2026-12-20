"""Unpack verified release assets. No downloads or implicit profile changes."""
from pathlib import Path
import argparse,hashlib,json,zipfile,shutil
root=Path(__file__).resolve().parent
ap=argparse.ArgumentParser()
ap.add_argument("profile",choices=["core","full"])
ap.add_argument("packs",type=Path)
ap.add_argument("--verification",action="store_true")
ap.add_argument("--rebuild-index",action="store_true",help="omit precomputed index for a subsequent index build")
args=ap.parse_args()
catalog=json.loads((root/"assets.json").read_bytes())
keys=["S0"]
if args.profile=="full":
    keys+=["model"]+([] if args.rebuild_index else ["index"])
if args.verification: keys.append("verification")
for key in keys:
    pack=catalog[key]
    src=args.packs/pack["file"]
    with src.open("rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest()!=pack["sha256"]:
            raise SystemExit(f"Checksum mismatch: {src.name}")
        with zipfile.ZipFile(stream) as z:
            for item in z.infolist():
                dst=root/item.filename
                if not dst.resolve().is_relative_to(root): raise ValueError(item.filename)
                if dst.exists():
                    with z.open(item) as a,dst.open("rb") as b:
                        if hashlib.file_digest(a,"sha256").digest()!=hashlib.file_digest(b,"sha256").digest():
                            raise SystemExit(f"Existing file differs: {dst}. Use a clean directory.")
                    continue
                dst.parent.mkdir(parents=True,exist_ok=True)
                with z.open(item) as a,dst.open("xb") as b: shutil.copyfileobj(a,b)
    print(key,"verified")
(root/".basira-profile").write_text(args.profile,encoding="ascii")
print("Profile:",args.profile)
