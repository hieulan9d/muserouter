"""V52 Producer: sample media, negotiate a bounded edit list, validate before render."""
import base64
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess

import requests
from PIL import Image, ImageDraw

PACK = Path(__file__).resolve().parents[1]


def catalog(assets, kind):
    files = {}
    roots = [Path(assets)] if (PACK / "snapshot.json").exists() else [PACK.parents[1] / "assets", Path(assets)]
    for root in roots:
        for file in sorted((root / kind).glob("*.mp3")):
            files[file.name] = str(file)
    return files


def sample(prod, sources, ffmpeg):
    images = []
    for offset in range(0, len(sources), 6):
        group = sources[offset:offset+6]
        sheet = Image.new("RGB", (720, 280 * len(group)))
        for row, (sid, duration) in enumerate(group):
            if not re.fullmatch(r"[\w-]+", sid):
                raise ValueError("ID cảnh không hợp lệ")
            clip = prod / "clips_raw" / f"{sid}_muse_raw.mp4"
            for col, fraction in enumerate((.10, .36, .64, .9)):
                t = round(duration * fraction, 2)
                data = subprocess.check_output([ffmpeg, "-v", "error", "-ss", str(t), "-i", str(clip),
                    "-frames:v", "1", "-vf", "scale=180:254:force_original_aspect_ratio=decrease",
                    "-f", "image2pipe", "-vcodec", "mjpeg", "-"])
                frame = Image.open(io.BytesIO(data))
                xy = (180 * col, 280 * row)
                sheet.paste(frame, (xy[0] + (180-frame.width)//2, xy[1]+23))
                ImageDraw.Draw(sheet).text(xy, f"{sid} {t}s")
        name = prod / f"producer_frames_{offset//6+1}.jpg"
        sheet.save(name, quality=87)
        images.append({"type":"image_url","image_url":{"url":"data:image/jpeg;base64," +
                       base64.b64encode(name.read_bytes()).decode()}})
    return images


def number(value, low, high):
    if type(value) not in (float, int) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{value!r} ngoài khoảng {low}..{high}")
    return value


def validate(plan, base, forensic, sfx, bgm):
    cuts = plan["cuts"]
    if not isinstance(cuts, list) or len(cuts) != len(base):
        raise ValueError("Sai số cảnh")
    result = []
    for seg, cut in zip(base, cuts):
        if cut["id"] != seg["id"]:
            raise ValueError("Giữ đúng thứ tự và ID cảnh")
        if seg["src"] == "BRIDGE":
            result.append(dict(seg))
            continue
        info = forensic[seg["src"]]
        raw = float(info["raw_dur"])
        start = number(cut["start"], 0, raw)
        end = number(cut["end"], start+.5, raw)
        # Preserve complete speech on any source that has no later full story take.
        if not any(s["src"] == seg["src"] and s["id"].endswith("_story") and s != seg for s in base):
            if info.get("w0") is not None and info.get("we") is not None:
                start = min(start, max(0, info["w0"]-.12))
                end = max(end, min(raw, info["we"]+.16))
        if type(cut.get("silence_drop", False)) is not bool:
            raise ValueError("silence_drop cần boolean")
        result.append(dict(seg, ss=start, dur=end-start, zoom=number(cut["zoom"],1,1.18),
            j=-min(start, number(cut.get("j",0),0,.35)) if result else 0,
            l=min(raw-end,number(cut.get("l",0),0,.35)),
            silence_drop=cut.get("silence_drop",False),
            fi=number(cut.get("fi",seg.get("fi",0)),0,.4),
            fo=number(cut.get("fo",seg.get("fo",0)),0,.4)))
    lengths = {s["id"]: round(s["dur"]*30)/30 for s in result}
    for key, library, cap in (("sfx_cues",sfx,3*len(base)),("music",bgm,len(base))):
        cues = plan[key]
        if not isinstance(cues,list) or len(cues)>cap or (key=="music" and not cues):
            raise ValueError("Số cue không hợp lệ: "+key)
        for cue in cues:
            if cue["file"] not in library or cue["id"] not in lengths:
                raise ValueError("Sai tên tệp hoặc ID: "+str(cue)[:150])
            number(cue["db"],-40,-8)
            number(cue.get("offset",0),0,lengths[cue["id"]]-.04)
            if key=="sfx_cues":
                number(cue.get("duration",1.2),.1,5)
    indices = [list(lengths).index(c["id"]) for c in plan["music"]]
    if indices != sorted(set(indices)) or indices[0]!=0 or any(c.get("offset",0) for c in plan["music"]):
        raise ValueError("Nhạc phải bắt đầu ở cảnh đầu và theo thứ tự")
    return result


def plan_edit(prod, assets, bp, forensic, base, ffmpeg):
    prod = Path(prod)
    sfx, bgm = catalog(assets,"sfx"), catalog(assets,"bgm")
    role = Path(os.getenv("SWARM_PRODUCER_DIR") or PACK/"01_Skills_Theo_Vai_Tro/03_role_producer")
    docs = [role/"AGENT.md",role/"skills/cinema-post-mix-v52/SKILL.md"]
    system = "\n".join(p.read_text(encoding="utf-8-sig") for p in docs)
    system += "\nPhong cách tham khảo: " + os.getenv("SWARM_PRODUCER_PROFILE","{}")
    print("Producer đã đọc AGENT.md và cinema-post-mix-v52/SKILL.md", flush=True)
    sources = [(s["id"],float(forensic[s["id"]]["raw_dur"])) for s in bp["shots"]]
    images = sample(prod,sources,ffmpeg)
    print(f"Producer: {len(sources)} clip, 4 khung hình/clip, {len(sfx)} SFX, {len(bgm)} BGM",flush=True)
    context = dict(hook_mode=bp["hook_mode"], scenes=[{k:s.get(k) for k in ("id","dialogue","action")} for s in bp["shots"]],
        transcript={sid:{k:forensic[sid].get(k) for k in ("raw_dur","w0","we","transcript")} for sid,_ in sources},
        segments=base, sfx=list(sfx), bgm=list(bgm), requested_sfx=bp.get("sfx_cues"), moods=bp.get("bgm_moods"),
        feedback=os.getenv("SWARM_EDIT_FEEDBACK","")[:1800])
    prompt = """Phân tích biểu cảm, nhịp thoại và hình đính kèm. Giữ hook_mode đã duyệt, màu Kodak theo skill.
Trả duy nhất JSON {"reason":"lý do dựng","cuts":[{"id":"id segment","start":0,"end":4,"zoom":1.02,"j":0.1,"l":0.1,"fi":0.1,"fo":0,"silence_drop":false}],"sfx_cues":[{"id":"id segment","file":"tên mp3","offset":0.2,"duration":1,"db":-18}],"music":[{"id":"id segment đầu tiên","file":"tên mp3","db":-20}]}.
Mỗi segment một cut theo thứ tự, BRIDGE chỉ cần id. start/end tính theo giây trong clip nguồn, tối thiểu 0.5s, end <= raw_dur. Giữ trọn thoại. Zoom 1..1.18, J/L 0..0.35, fade fi/fo 0..0.4. Chọn SFX theo hành động, ưu tiên requested_sfx, offset từ đầu segment, duration 0.1..5. Nhạc bắt đầu từ segment đầu, thêm cue khi đổi nhạc theo thứ tự. db từ -40 đến -8. Chỉ dùng tên file trong thư viện. Dữ liệu:\n"""
    messages = [{"role":"system","content":system},{"role":"user","content":[
        {"type":"text","text":prompt+json.dumps(context,ensure_ascii=False)},*images]}]
    for attempt in range(2):
        r = requests.post(os.environ["MUSE_API_BASE"].rstrip("/")+"/chat/completions",
            headers={"Authorization":"Bearer "+os.environ["MUSE_API_KEY"]},
            json={"model":os.getenv("SWARM_EDIT_MODEL","muse-chat"),"messages":messages,
                  "temperature":.25,"stream":False,"user":"producer-"+prod.parent.name+str(attempt)},
            timeout=(10,180),allow_redirects=False)
        if r.status_code != 200:
            raise RuntimeError(f"Producer API HTTP {r.status_code}")
        content = r.json()["choices"][0]["message"]["content"]
        try:
            plan = json.loads(content[content.index("{"):content.rindex("}")+1])
            segments = validate(plan,base,forensic,sfx,bgm)
            break
        except (KeyError,TypeError,ValueError) as err:
            if attempt:
                raise ValueError(f"Producer trả kế hoạch không hợp lệ: {err}") from err
            messages.extend([{"role":"assistant","content":content},{"role":"user","content":f"Sửa JSON: {err}"}])
    plan.update(hook_mode=bp["hook_mode"], grade="Kodak 2383 Lifted", applied=segments)
    (prod/"edit_plan.json").write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding="utf8")
    print(f"Đã duyệt cấu trúc edit_plan.json: {len(segments)} cảnh, {len(plan['sfx_cues'])} SFX, {len(plan['music'])} đoạn nhạc",flush=True)
    return segments,plan,sfx,bgm

