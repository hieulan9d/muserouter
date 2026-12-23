"""Build a public Muse Studio catalog without publishing workflow internals."""

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit


def entry(file: Path, base: str) -> dict:
    data = json.loads(file.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Cần một đối tượng JSON")
    slug = file.parent.name
    if not re.fullmatch(r"[a-z0-9_][a-z0-9_-]{0,63}", slug) or slug.endswith("-") or data.get("id") != slug:
        raise ValueError("id phải trùng tên thư mục, dài 1–64 ký tự a-z, 0-9, _ hoặc - (không có - ở hai đầu)")
    pack = {"id": slug}
    for key, default in (("name", None), ("version", None), ("category", "general"), ("description", ""), ("icon", "🎬")):
        value = data.get(key, default)
        if not isinstance(value, str) or (key in ("name", "version") and not value.strip()):
            raise ValueError(f"Thiếu hoặc sai trường {key}")
        pack[key] = value.strip()
    tags = data.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise ValueError("tags phải là danh sách chuỗi")
    pack["tags"] = tags
    pricing = data.get("pricing")
    if not isinstance(pricing, dict) or pricing.get("type") not in ("free", "paid"):
        raise ValueError("Phải khai báo pricing.type là free hoặc paid")
    if file.name == "workflow.json":
        for key in ("agents", "steps"):
            if not isinstance(data.get(key), list) or not data[key]:
                raise ValueError(f"workflow.json cần danh sách {key} khác rỗng")
        pack["agentCount"] = len(data["agents"])
    elif type(data.get("agentCount")) is int and data["agentCount"] >= 0:
        pack["agentCount"] = data["agentCount"]

    if pricing["type"] == "paid":
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]{0,99}", pack["version"]):
            raise ValueError("Phiên bản không hợp lệ cho tên ZIP trả phí")
        price = pricing.get("priceVnd")
        url = pricing.get("buyUrl")
        if type(price) is not int or price <= 0:
            raise ValueError("pricing.priceVnd phải là số nguyên dương")
        if not isinstance(url, str) or not url.startswith("https://") or not urlsplit(url).hostname or urlsplit(url).username:
            raise ValueError("pricing.buyUrl phải là URL HTTPS công khai")
        pack["pricing"] = {"type": "paid", "priceVnd": price, "buyUrl": url}
        if file.name == "workflow.json":
            print(f"Cảnh báo: giữ riêng tư thư mục {slug}. Chỉ đưa listing.json lên GitHub công khai.", file=sys.stderr)
    else:
        if file.name != "workflow.json":
            raise ValueError("Gói miễn phí cần workflow.json")
        pack["pricing"] = {"type": "free"}
        pack["source"] = {"type": "github", "url": f"{base}/{slug}"}
    return pack


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Tạo catalog.json cho chợ Muse Studio. Không tải tệp lên mạng.",
        epilog="Mỗi thư mục con có id trùng tên thư mục, name, version và pricing.type. "
        "Gói free dùng workflow.json. Gói paid chỉ công khai listing.json với pricing.priceVnd "
        "và pricing.buyUrl HTTPS. Giữ mã nguồn trả phí ngoài kho GitHub công khai.",
    )
    parser.add_argument("root", type=Path, help="Thư mục chứa các thư mục skill")
    parser.add_argument("--repo", required=True, help="Chủ sở hữu/tên kho GitHub công khai, ví dụ owner/kho-skill")
    parser.add_argument("--ref", default="main", help="Nhánh không chứa dấu / hoặc SHA commit (mặc định main)")
    parser.add_argument("--prefix", default="", help="Đường dẫn từ gốc kho tới thư mục chứa skill, ví dụ skills")
    parser.add_argument("--output", type=Path, default=Path("catalog.json"), help="Tệp đầu ra (mặc định ./catalog.json)")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", args.repo) or args.repo.split("/")[1] in (".", ".."):
        parser.error("--repo cần dạng owner/repo")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.ref) or args.ref in (".", ".."):
        parser.error("--ref không hợp lệ")
    base = f"https://github.com/{args.repo}/tree/{args.ref}"
    if args.prefix:
        if "\\" in args.prefix or any(p in ("", ".", "..") for p in args.prefix.split("/")):
            parser.error("--prefix cần đường dẫn tương đối dùng dấu /")
        base += "/" + quote(args.prefix)
    packs = []
    try:
        for folder in sorted(args.root.iterdir()):
            if not folder.is_dir() or folder.name.startswith("."):
                continue
            files = [f for f in (folder / "listing.json", folder / "workflow.json") if f.is_file()]
            if not files:
                continue
            if len(files) > 1:
                parser.error(f"{folder}: chỉ dùng một trong hai tệp listing.json hoặc workflow.json")
            try:
                packs.append(entry(files[0], base))
            except ValueError as exc:
                parser.error(f"{files[0]}: {exc}")
        if not packs:
            parser.error("Không có skill, dừng để tránh ghi đè danh mục hiện có")
        if args.output.name.lower() in ("listing.json", "workflow.json"):
            parser.error("Không ghi đè tệp mô tả skill")
        catalog = {"schemaVersion": 1, "packs": packs}
        args.output.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        parser.error(str(exc))
    print(f"{args.output}: {len(packs)} skill")


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    main()
