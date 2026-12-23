"""Offline Gate 2: real frame timelines, no browser, encoder service or Whisper model."""
import base64
import hashlib
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from test_v52_media_inputs import media, sha  # noqa: F401


def test_gate2_samples_all_30s_and_preserves_requested_action_times(tmp_path, media):
    runner, _, image = media
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe"):
        pytest.skip("requires ffmpeg + ffprobe")
    clip = tmp_path / "S05_muse_raw.mp4"
    subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=120x200:rate=30:duration=30", "-an", "-c:v", "mpeg4", str(clip)],
                   check=True, timeout=30)
    original = sha(clip)
    shot = dict(id="S05", dur=30, action_times_sec=[0.4, 14.2, 26.5])
    runner.clip_frame_sheet(ffmpeg, tmp_path, [shot], tmp_path)
    sheet = tmp_path / "QC_CLIP_FRAMES.jpg"
    with image.open(sheet) as im:
        assert im.size == (216 * 4, 410 * 4)
    proof = json.loads((tmp_path / "QC_CLIP_FRAMES.json").read_text())
    assert proof["sheetSha256"] == sha(sheet) and sha(clip) == original
    assert all(row["sha256"] == original and row["scene"] == "S05" for row in proof["rows"])
    first, second, last, action = (row["frames"] for row in proof["rows"])
    assert [r["sample"] for r in second] == ["start","middle","end","motion"]
    assert [r["index"] for r in [first[0],second[0],last[0],last[2]]] == [0,300,600,899]
    assert [r["seconds"] for r in action] == shot["action_times_sec"]
    with pytest.raises(ValueError, match="action_times_sec"):
        runner.clip_frame_sheet(ffmpeg, tmp_path, [{**shot, "action_times_sec":[31]}], tmp_path)


@pytest.mark.parametrize("duration",[3,4,10,15,20,30,31,10.5,"10",True])
def test_v52_duration_never_clamps_explicit_v2(duration,media,monkeypatch):
    _,driver,_=media
    monkeypatch.setenv("SWARM_VIDEO_MODEL",driver.VIDEO_V2)
    if type(duration) is int and 4<=duration<=30:
        assert driver.video_seconds(duration)==duration
    else:
        with pytest.raises(ValueError,match="4 to 30"):
            driver.video_seconds(duration)


@pytest.mark.parametrize("verification", ["unverified","mock"])
def test_v2_unproven_preflight_blocks_both_generation_posts(tmp_path,media,monkeypatch,verification):
    _,driver,image=media
    frame=tmp_path/"frame.jpg"
    image.new("RGB",(36,64),"green").save(frame)
    monkeypatch.setenv("SWARM_IMAGE_MODEL",driver.IMAGE_V2)
    monkeypatch.setenv("SWARM_VIDEO_MODEL",driver.VIDEO_V2)
    calls=[]
    def preflight(method,url,key,body,**kwargs):
        calls.append((method,url))
        return dict(object="media.preflight",model=body["model"],available=True,verification=verification)
    monkeypatch.setattr(driver,"http_json",preflight)
    with pytest.raises(RuntimeError,match="not eligible"):
        driver.muse_gen_keyframe("I","fixture",[],str(tmp_path/"image.jpg"))
    with pytest.raises(RuntimeError,match="not eligible"):
        driver.muse_gen_video("V","fixture",str(frame),30,str(tmp_path/"clip.mp4"))
    assert len(calls)==2 and all(method=="POST" and url.endswith("/media/preflight") for method,url in calls)
    assert not list(tmp_path.glob("*.json"))


def test_v2_ordered_receipts_checked_and_no_duplicate_on_resume(tmp_path,media,monkeypatch):
    runner,driver,image=media
    monkeypatch.setenv("SWARM_IMAGE_MODEL",driver.IMAGE_V2)
    monkeypatch.setenv("SWARM_VIDEO_MODEL",driver.VIDEO_V2)
    cast=tmp_path/"inputs"
    cast.mkdir()
    profiles=[]
    for i in range(10):
        name="C"+str(i)
        image.new("RGB",(16,16),(i*20,10,10)).save(cast/(name+".jpg"))
        profiles.append(dict(id=name,name=name,files=[name+".jpg"]))
    (cast/"cast.json").write_text(json.dumps(profiles),encoding="utf8")
    shot=dict(id="S05",dur=30,cast_ids=[p["id"] for p in profiles])
    bp=dict(episode_id="QC",shots=[shot])
    refs,_=runner._plan_references(shot,cast,bp,str(tmp_path))
    assert len(refs)==10
    with pytest.raises(ValueError,match="10"):
        driver._attachment_payload(refs+[refs[0]],None)
    shot["cast_ids"]=shot["cast_ids"][:5]
    payload=io.BytesIO()
    image.new("RGB",(36,64),"blue").save(payload,"JPEG")
    artifacts={"image":payload.getvalue(),"video":b"offline video fixture"}
    requests=[]
    inspected=[]
    def received(data):
        return [{"id":"file_"+str(i),"kind":"image","role":ref["role"],"order":i,
                 "sha256":hashlib.sha256(base64.b64decode(ref["source"].split(",")[1])).hexdigest()}
                 for i,ref in enumerate(data["reference_images"])]
    def transport(method,url,key,body=None,**kwargs):
        if url.endswith("/media/preflight"):
            inspected.append(body)
            return dict(object="media.preflight",model=body["model"],size=body["size"],duration=body.get("duration"),
                        available=True,verification="verified",
                        references=[dict(r,verification="verified") for r in received(body)])
        kind="video" if "/videos" in url else "image"
        if method=="POST":
            assert kwargs["request_key"] and "image" not in body
            requests.append(body)
            return {"id":"task_"+kind}
        data=requests[-1]
        receipts=received(data)
        assert len(receipts)==(6 if kind=="video" else 5)
        digest=hashlib.sha256(artifacts[kind]).hexdigest()
        out={"sha256":digest,"artifact_id":"vid_01.mp4" if kind=="video" else "img_02.jpg"}
        if kind=="video":
            assert data["duration"]==data["seconds"]==30 and receipts[0]["role"]=="first_frame"
            out.update(requested_duration=30,duration=30.0)
        return dict(status="succeeded",id="task_"+kind,actual_model=data["model"],requested_model=data["model"],
                    verification="verified",reference_receipts=receipts,output_check=out,
                    result={"url":"/v1/jobs/task_video/result"} if kind=="video" else
                           {"data":[{"url":"/v1/jobs/task_image/result"}]})
    class Fetch:
        def open(self,req,**kwargs):
            assert req.full_url.startswith("https://offline.invalid/v1/jobs/")
            assert req.get_header("Authorization") == "Bearer local-test-key"
            return io.BytesIO(artifacts["video" if "/task_video/" in req.full_url else "image"])
    monkeypatch.setattr(driver,"http_json",transport)
    monkeypatch.setattr(driver.urllib.request,"build_opener",lambda *args:Fetch())
    runner.run_stage1_keyframes(str(tmp_path),bp,str(cast),str(tmp_path))
    frame=tmp_path/"02_keyframes"/"kf_S05.jpg"
    proof=json.loads(Path(str(frame)+".references.json").read_text())
    assert len(proof["v2Proof"]["receipts"])==5
    reports=tmp_path/"04_qc_reports"
    reports.mkdir(exist_ok=True)
    checks=[dict(lock=n,status="pass",evidence="fixture "+n)
            for n in ("identity","wardrobe","placement","environment","props","action")]
    (reports/"scene_qc.json").write_text(json.dumps({"scenes":[dict(id="S05",status="locked",checks=checks,
        imageSha256=sha(frame),references=proof["references"])]}))
    (reports/"gate1_score.json").write_text(json.dumps(dict(verdict="PASS",hard_fails=[],score=98)))
    monkeypatch.setattr(driver,"clip_info",lambda _:dict(duration=30,width=720,height=1280))
    monkeypatch.setattr(runner,"probe_clip",lambda _:dict(duration=30))
    runner.run_stage2_shoot_and_whisper(str(tmp_path),bp)
    runner.run_stage1_keyframes(str(tmp_path),bp,str(cast),str(tmp_path))
    runner.run_stage2_shoot_and_whisper(str(tmp_path),bp)
    clip=tmp_path/"03_production"/"clips_raw"/"S05_muse_raw.mp4"
    receipt=json.loads(Path(str(clip)+".scene.json").read_text())
    assert len(receipt["v2Proof"]["receipts"])==6
    assert receipt["requestedDuration"]==30 and receipt["v2Proof"]["sha256"]==sha(clip)
    assert "base64" not in str(receipt) and "local-test-key" not in str(receipt)
    assert inspected==requests
    assert [b["model"] for b in requests]==[driver.IMAGE_V2,driver.VIDEO_V2]
    monkeypatch.setattr(driver,"clip_info",lambda _:dict(duration=10))
    with pytest.raises(RuntimeError,match="Incomplete media; review scenes: S05"):
        runner.run_stage2_shoot_and_whisper(str(tmp_path),bp)
    assert len(requests)==2


def _local_wave(tmp_path, kind, *, db=-15, **kwargs):
    import math
    import struct
    import wave
    root = tmp_path / ".snapshot" / "inputs"
    root.mkdir(parents=True,exist_ok=True)
    src = tmp_path / (kind + ".wav")
    samples = [int(16000*math.sin(2*math.pi*i*(440 if kind=="dialogue" else 250)/16000)) for i in range(8000)]
    with wave.open(str(src), "wb") as pcm:
        pcm.setparams((1,2,16000,len(samples),"NONE",""))
        pcm.writeframes(struct.pack("<8000h",*samples))
    digest=sha(src)
    shutil.copyfile(src,root / ("mix_"+digest+".wav"))
    return dict(kind=kind,sha256=digest,offset_sec=0,db=db,**kwargs)


def _write_audio(tmp_path, *tracks, mode="hybrid"):
    path=tmp_path / ".snapshot" / "inputs" / "v52-audio.json"
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(dict(schemaVersion=1,mode=mode,show_cta=False,tracks=tracks)),encoding="utf8")


def test_audio_profile_fail_closed_and_no_repeat_hook(tmp_path,media):
    runner,_,_=media
    bp=dict(shots=[dict(id="S01",speaker="An",dialogue="Áo này.",dur=5)])
    cue=_local_wave(tmp_path,"dialogue",scene="S01",character="An",line="Áo này.")
    for tracks,mode in [([],"recorded"),([cue],"muse"),([cue,cue],"hybrid"),
            ([dict(cue,character="B")],"hybrid"),([dict(cue,line="X")],"hybrid"),
            ([dict(cue,kind="voice")],"hybrid"),([dict(cue,db=999)],"hybrid"),
            ([dict(cue,sha256="0"*64)],"hybrid"),([dict(cue,path="../../test.wav")],"hybrid")]:
        _write_audio(tmp_path,*tracks,mode=mode)
        with pytest.raises(ValueError):
            runner._audio_profile(tmp_path,bp)
    _write_audio(tmp_path,cue,mode="recorded")
    profile=runner._audio_profile(tmp_path,bp)
    cuts=[dict(src="S01",id="H01",t_start=0,exact_dur=2),
          dict(src="S01",id="S01_story",t_start=5,exact_dur=3)]
    assert [c["at"] for c in runner._audio_cues(profile,cuts,8)]==[5]
    cuts[1]["exact_dur"]=.4
    with pytest.raises(ValueError,match="lose"):
        runner._audio_cues(profile,cuts,8)


def test_real_ffmpeg_stage3_no_overlay_local_music_and_spoken_source(tmp_path,media,monkeypatch):
    """Physical mux/decode, a fixed offline edit and an intentionally failed QC stub, not Gate signoff."""
    import sys
    import types
    sf=pytest.importorskip("soundfile")
    np=pytest.importorskip("numpy")
    ffmpeg=shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe"):
        pytest.skip("requires FFmpeg")
    runner,_,_=media
    monkeypatch.setattr(runner,"render_cta_overlay_png",lambda *a,**kw:pytest.fail("overlay not opted in"))
    monkeypatch.setattr(runner,"detect_video_encoder",lambda _:["-c:v","libx264","-preset","ultrafast"])
    monkeypatch.setattr(runner,"W",180)
    monkeypatch.setattr(runner,"H",320)
    prod=tmp_path/"03_production"
    clips=prod/"clips_raw"
    clips.mkdir(parents=True)
    bp=dict(episode_id="Fixture",hook_mode="SILENT_CONTRAST",shots=[
        dict(id="S01",dur=4,dialogue=""),dict(id="S02",dur=4,dialogue="Áo này.",speaker="An")])
    forensic={}
    original={}
    for s in bp["shots"]:
        sid=s["id"]
        raw=clips/(sid+"_muse_raw.mp4")
        subprocess.run([ffmpeg,"-nostdin","-loglevel","error","-f","lavfi","-i",
                        "testsrc2=size=180x320:rate=30:duration=4","-f","lavfi","-i",
                        "sine=frequency=1050:duration=4","-c:v","mpeg4","-c:a","aac",str(raw)],
                       check=True,timeout=30)
        original[raw]=sha(raw)
        forensic[sid]=dict(raw_dur=4,w0=None)
    voice=_local_wave(tmp_path,"dialogue",scene="S02",character="An",line="Áo này.")
    music=_local_wave(tmp_path,"music")
    _write_audio(tmp_path,music,voice)
    monkeypatch.setitem(sys.modules,"producer_edit",types.SimpleNamespace(
        plan_edit=lambda *a:(a[4],dict(music=[dict(file="never_used")],sfx_cues=[]),{},{})))
    qc=tmp_path/"qc_fixture.py"
    qc.write_text("from pathlib import Path\nf=Path(__file__).with_suffix('.qc_audit.json')\n"
                  "f.write_text('{}')\nprint('Audit JSON:', f)\nraise SystemExit(1)\n")
    summary=runner.run_stage3_assemble_and_inspect(str(tmp_path),bp,forensic,str(tmp_path),str(qc))
    assert summary["qc_rc"]==1 and 7<summary["dur_sec"]<8
    assert all(sha(raw)==digest for raw,digest in original.items())
    report=json.loads((prod/"audio_mix.json").read_text())
    assert report["show_cta"] is False and report["lipSync"]=="not_verified"
    assert report["technical"]["decoded"] and report["technical"]["blackStarts"]==[]
    assert [c["sha256"] for c in report["tracks"]]==[music["sha256"],voice["sha256"]]
    line=report["tracks"][1]
    assert "line" not in line and "wav" not in line and 3<line["at"]<4
    speech,sr=sf.read(prod/"build_v52"/"stem_dlg.wav")
    bgm,_=sf.read(prod/"build_v52"/"stem_bgm.wav")
    at=round(line["at"]*sr)
    assert np.max(np.abs(speech[at:at+sr//2]))>.05 and np.max(np.abs(speech[at+sr:]))==0
    playing, quiet = np.max(np.abs(bgm[:sr])), np.max(np.abs(bgm[-sr:]))
    assert quiet > .05 and .55 <= playing / quiet <= .60  # music ducked under source audio
    probe=json.loads(subprocess.check_output([shutil.which("ffprobe"),"-v","error","-show_streams",
                     "-of","json",summary["final_mp4"]]))
    assert [s["codec_name"] for s in probe["streams"]]==["h264","aac"]
    assert abs(float(probe["streams"][0]["duration"])-float(probe["streams"][1]["duration"]))<.05


def test_v2_rejects_swapped_receipts_model_and_short_result(media):
    _,driver,_=media
    model=driver.VIDEO_V2
    refs=[dict(role="first_frame",sha256="a"*64),dict(role="prop",sha256="b"*64)]
    rows=[dict(id=f"ref_{i}",order=i,kind="image",**ref) for i,ref in enumerate(refs)]
    check=dict(requested_duration=30,duration=30,sha256="f"*64)
    task=dict(id="actual",status="succeeded",verification="verified",requested_model=model,
              actual_model=model,reference_receipts=rows,output_check=check)
    assert driver._v2_proof(task,"actual",model,refs,30)["receipts"]==rows
    for patch in [dict(reference_receipts=rows[::-1]),dict(reference_receipts=rows[:1]),
                  dict(reference_receipts=[rows[0],dict(rows[1],id="ref_0")]),
                  dict(actual_model="muse-video"),dict(output_check=dict(check,duration=10)),dict(verification="mock")]:
        with pytest.raises(RuntimeError):
            driver._v2_proof({**task,**patch},"actual",model,refs,30)


def test_v52_frozen_scene_policy_voice_cast_modes_and_no_model_paths(tmp_path,media,monkeypatch):
    runner,driver,_=media
    monkeypatch.setenv("SWARM_VIDEO_MODEL",driver.VIDEO_V2)
    shot=dict(id="S01",speaker="An",cast_ids=["a","b"],dialogue="Thử mẫu.")
    bp={"shots":[shot,dict(id="S02",speaker="Bình",cast_ids=["b"],dialogue="Không gửi mẫu An.")]}
    snapshot=tmp_path/".snapshot"
    inputs=snapshot/"inputs"
    cast=inputs/"cast.json"
    cue=_local_wave(tmp_path,"dialogue",scene="S01",character="An",line="Thử mẫu.")
    raw=inputs/("mix_"+cue["sha256"]+".wav")
    cast.write_text(json.dumps([{"id":"a","name":"An"},{"id":"b","name":"Bình"}]))
    profile=inputs/"v52-audio.json"
    def seal(scoped):
        profile.write_text(json.dumps(scoped))
        items={str(f.relative_to(snapshot)):sha(f) for f in (cast,profile,raw)}
        (snapshot/"snapshot.json").write_text(json.dumps({"files":items}))
    row=dict(kind="voice",sha256=cue["sha256"],character="a",authorized=True,scenes=["S01"])
    seal({"library":[row]})
    plan=runner._v52_scene_media(tmp_path,bp)
    assert list(plan)==["S01"] and plan["S01"]["refs"][0]["sha256"]==sha(raw)
    assert plan["S01"]["refs"][0]["role"]=="voice"
    seal({"library":[dict(row,scenes=["S02"])]})
    with pytest.raises(ValueError,match="speaker"):
        runner._v52_scene_media(tmp_path,bp)
    seal({"library":[dict(row,authorized=False)]})
    with pytest.raises(ValueError,match="Invalid scoped"):
        runner._v52_scene_media(tmp_path,bp)
    seal({"library":[row],"shot_modes":[{"scene":"S01","mode":"direct"}]})
    assert runner._v52_scene_media(tmp_path,bp)["S01"]["storyboard"] is False
    raw.write_bytes(b"changed after snapshot")
    with pytest.raises(ValueError,match="changed frozen media"):
        runner._v52_scene_media(tmp_path,bp)
    seal({"library":[dict(row,scenes=[])]})
    assert runner._v52_scene_media(tmp_path,bp)=={}


def test_video_profile_upload_preflight_and_recovery_do_not_send_twice(tmp_path,media,monkeypatch):
    _,driver,image=media
    monkeypatch.setenv("SWARM_VIDEO_MODEL",driver.VIDEO_V2)
    frame=tmp_path/"frame.jpg"
    image.new("RGB",(36,64),"green").save(frame)
    refs=[_local_wave(tmp_path,"dialogue",scene="S01",character="An",line="Fixture.")]
    records=[dict(kind="audio",role="voice",name="Voice_1",sha256=refs[0]["sha256"],
                  path=str(tmp_path/".snapshot"/"inputs"/("mix_"+refs[0]["sha256"]+".wav")))]
    for kind,role,data in [("video","performance",b"offline acting mp4 fixture"),
                           ("video","previous_video",b"offline approved clip fixture")]:
        f=tmp_path/(role+".mp4")
        f.write_bytes(data)
        records.append(dict(kind=kind,role=role,name=role,sha256=sha(f),path=str(f)))
    uploads,events=[],[]
    expected=[]
    result=tmp_path/"clip.mp4"
    damaged=True
    def opener(req,**_):
        assert req.get_header("Authorization")=="Bearer local-test-key"
        if req.full_url.endswith("/files"):
            file=records[len(uploads)%3]
            data=Path(file["path"]).read_bytes()
            assert data in req.data and ('name="kind"\r\n\r\n'+file["kind"]).encode() in req.data
            upload=dict(id="file_"+str(len(uploads)).zfill(32),kind=file["kind"],sha256=file["sha256"],size=len(data))
            uploads.append(upload)
            return io.BytesIO(json.dumps(upload).encode())
        assert req.full_url.endswith("/jobs/task_fixture/result")
        return io.BytesIO(b"artifact")
    def transport(method,url,key,body=None,**kwargs):
        events.append((method,url))
        if url.endswith("/media/preflight"):
            uploaded={r["id"]:r for r in uploads}
            by_order=sorted([*body["reference_images"],*body["reference_videos"],*body["reference_audios"],
                             body["previous_video"]],key=lambda r:r["order"])
            assert [r["role"] for r in by_order]==["first_frame","voice","performance","previous_video"]
            expected.clear()
            for i,ref in enumerate(by_order):
                u=uploaded.get(ref.get("file_id"))
                digest=u["sha256"] if u else hashlib.sha256(base64.b64decode(ref["source"].split(",")[1])).hexdigest()
                expected.append(dict(id="f_"+str(i),kind=u["kind"] if u else "image",sha256=digest,
                                     role=ref["role"],order=i,verification="verified"))
            if damaged:
                return dict(object="media.preflight",model=body["model"],available=True,verification="verified",
                            size=body["size"],duration=10,references=[*expected[:1],*expected[2:]])
            return dict(object="media.preflight",model=body["model"],available=True,verification="verified",
                        size=body["size"],duration=10,references=expected)
        if method=="POST":
            assert kwargs["request_key"]
            raise TimeoutError("lost response after acceptance")
        if url.endswith("/by-key/current"):
            assert kwargs["request_key"]
            return {"id":"task_fixture"}
        return dict(id="task_fixture",status="succeeded",verification="verified",
                    requested_model=driver.VIDEO_V2,actual_model=driver.VIDEO_V2,reference_receipts=expected,
                    output_check={"artifact_id":"vid_01.mp4","sha256":hashlib.sha256(b"artifact").hexdigest(),
                                  "duration":10,"requested_duration":10},
                    result={"url":"/v1/jobs/task_fixture/result"})
    monkeypatch.setattr(driver.urllib.request,"build_opener",lambda *args:type("Router",(),{"open":staticmethod(opener)})())
    monkeypatch.setattr(driver,"http_json",transport)
    monkeypatch.setattr(driver,"clip_info",lambda _:dict(duration=10,width=720,height=1280))
    def run():
        return driver.muse_gen_video("S01","scoped fixture",str(frame),10,str(result),media_refs=records)
    with pytest.raises(RuntimeError,match="Incomplete preflight"):
        run()
    assert not Path(str(result)+".scene.json").exists()
    damaged=False
    with pytest.raises(TimeoutError,match="lost response"):
        run()
    assert run()["duration"]==10
    assert len(uploads)==6 and sum(m=="POST" and u.endswith("/videos") for m,u in events)==1
    assert sum(u.endswith("/by-key/current") for m,u in events)==1
    state=json.loads(Path(str(result)+".scene.json").read_text())
    assert [ref["kind"] for ref in state["v2Proof"]["receipts"]]==["image","audio","video","video"]
    assert state["v2Proof"]["sha256"]==sha(result)


def test_v52_real_router_asgi_file_upload_preflight_never_promotes_mock(tmp_path,media,monkeypatch,client,auth):
    _,driver,image=media
    monkeypatch.setenv("SWARM_VIDEO_MODEL",driver.VIDEO_V2)
    monkeypatch.setattr(driver,"load_muse_config",lambda:("http://testserver/v1",auth["Authorization"].split()[1]))
    frame=tmp_path/"frame.jpg"
    image.new("RGB",(36,64),"green").save(frame)
    cue=_local_wave(tmp_path,"dialogue",scene="S01",character="An",line="Tín hiệu tổng hợp.")
    digest=cue["sha256"]
    wav=tmp_path/".snapshot"/"inputs"/("mix_"+digest+".wav")
    calls=[]
    def opener(req,**_):
        url=req.full_url.removeprefix("http://testserver")
        calls.append(url)
        response=client.request(req.get_method(),url,headers=dict(req.header_items()),content=req.data)
        assert response.status_code in (200,201),response.json()
        if url.endswith("/media/preflight"):
            evidence=response.json()
            assert evidence["verification"]=="mock"
            assert [r["role"] for r in evidence["references"]]==["first_frame","voice"]
            assert evidence["references"][1]["sha256"]==digest
        return io.BytesIO(response.content)
    monkeypatch.setattr(driver.urllib.request,"build_opener",lambda *args:type("Router",(),{"open":staticmethod(opener)})())
    # Use the real module-level transport rather than the network-denying fixture.
    import importlib.util
    spec=importlib.util.spec_from_file_location("v52_real_contract_driver",driver.__file__)
    real=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real)
    monkeypatch.setattr(driver,"http_json",real.http_json)
    with pytest.raises(RuntimeError,match="no generation sent"):
        driver.muse_gen_video("S01","Use @Voice as reference",str(frame),10,str(tmp_path/"out.mp4"),
            media_refs=[dict(role="voice",kind="audio",name="Voice",sha256=digest,path=str(wav))])
    assert calls==["/v1/files","/v1/media/preflight"]
    assert not client.app.state.services.tasks.list()
