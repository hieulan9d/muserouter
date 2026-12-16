import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { SceneRepairButtons, SceneRecoveryButtons } from "../src/pages/swarm/scenes";
import { ProjectDataPanel } from "../src/pages/swarm/project-data-panel";
import { ClipDetails, ContinuityDetails, MediaRecoveryDetails, clipQcDocument, continuityDocument, continuityReportPath, qcDocument, scopedPath, SceneDetails, sceneStatus } from "../src/pages/swarm/scene-qc";
import { changeSwarmScene, inspectScenes, type SwarmCharacterProfile } from "../src/services/api/swarm";

const run={projectId:"fixture",runId:"run1"};
const digest="a".repeat(64);
const fixture={
    id:"S06",status:"needs_review",score:81,attempts:2,version:digest,
    imagePath:"versions/gate1-example/02_keyframes/kf_S06.jpg",imageSha256:digest,
    findings:[{category:"prop",severity:"blocking",evidence:"Sai trạng thái",repair:"Mở hộp",preserve:"Giữ bàn"}],
    history:[{version:"v1",score:75,status:"needs_review"},{version:"v2",imagePath:"versions/old/frame.jpg",score:78}],
    references:[{id:"second",order:2,sha256:digest},{id:"first",order:1,sha256:digest,path:"01_blueprint/cast_refs/actor.jpg"}],
};
test("renders per-scene QC evidence, before and after, scoped sources and real reference order",()=>{
    const report=qcDocument.parse({schemaVersion:1,scenes:[fixture]}).scenes[0];
    const html=renderToStaticMarkup(createElement(SceneDetails,{run,report}));
    for(const detail of ["Cần can thiệp","81/100","Sửa: Mở hộp","Giữ: Giữ bàn","Đã sửa 2 lần",
        "runs/run1/versions/old/frame.jpg","runs/run1/versions/gate1-example/02_keyframes/kf_S06.jpg",
        "01_blueprint/cast_refs/actor.jpg",digest])assert.ok(html.includes(detail),detail);
    assert.ok(html.indexOf("1. first")>=0 && html.indexOf("1. first")<html.indexOf("2. second"));
    const first=renderToStaticMarkup(createElement(SceneDetails,{run,report:{...report,history:[report.history![0]]}}));
    assert.match(first,/không có ảnh lưu riêng/);
});
test("malformed reports and cross-run paths cannot be shown as a valid QC result",()=>{
    for(const scenes of [null,[fixture,fixture],[{...fixture,findings:[{}]}],[{...fixture,score:101}]])
        assert.equal(qcDocument.safeParse({schemaVersion:1,scenes}).success,false);
    for(const unsafe of ["runs/run2/frame.jpg","../frame.jpg","D:/frame.jpg","https://remote/image.png","/absolute.jpg"])
        assert.equal(scopedPath(run.runId,unsafe),undefined);
    assert.equal(scopedPath(run.runId,"02_keyframes\\kf_1.jpg"),"runs/run1/02_keyframes/kf_1.jpg");
    assert.equal(scopedPath(run.runId,"runs/run1/frame.jpg"),"runs/run1/frame.jpg");
    assert.deepEqual(["waiting_router","generating","qc","locked","needs_review"].map(sceneStatus),
        ["Chờ Router","Đang tạo","Đang QC","Đã khóa","Cần can thiệp"]);
});
function profiles(id:string,characters?:SwarmCharacterProfile[]) {
    return renderToStaticMarkup(createElement(ProjectDataPanel,{
        project:{id,name:id,packId:"nam-drama-muse-v52",mode:"gated",inputs:["unrelated.jpg"],
            projectData:characters ? {characters,sampleVideos:[]} : undefined},
        clearRequest:()=>{},onRefresh:async()=>{},onPreviewImage:()=>{},onApplySampleBrief:()=>{},
    }));
}
test("profiles stay project-scoped and never assign names from raw input order",()=>{
    const a=profiles("first",[{id:"one",name:"Alpha",imagePath:"project_data/characters/one.jpg",imageUrl:"/api/swarm/projects/foreign/file"}]);
    const b=profiles("second",[{id:"one",name:"Beta"}]);
    assert.match(a,/projects\/first\/file/);
    assert.doesNotMatch(a,/foreign|0\/1 hồ sơ/);
    assert.match(a,/Đang kiểm tra ảnh/);
    assert.match(b,/Beta/);
    assert.match(b,/Chưa liên kết/);
    assert.doesNotMatch(b,/Alpha|projects\/first|unrelated\.jpg/);
});
test("empty list waits for source verification; unavailable project data is not zero",()=>{
    const loading=profiles("old",[]);
    const error=profiles("old");
    assert.match(loading,/Đang đọc hồ sơ/);
    assert.match(error,/Lỗi đọc hồ sơ/);
    for(const html of [loading,error])assert.doesNotMatch(html,/Hồ sơ \(0\)|0\/0 hồ sơ|Chưa có hồ sơ nhân vật nào/);
});

test("Gate 2 results stay distinct from image QC; unscoped preview is omitted",()=>{
    const entry=clipQcDocument.parse({schemaVersion:1,scenes:[{id:"S06",status:"needs_review",score:90,sourcePath:"runs/foreign/frame.jpg",
        videoPath:"versions/gate2-v1/03_production/clips_raw/S06_muse_raw.mp4", videoSha256:digest,retryable:true,
        history:[{version:"0",videoPath:"versions/gate2-v0/03_production/clips_raw/S06_muse_raw.mp4",score:80}]}]}).scenes[0];
    const html=renderToStaticMarkup(createElement(ClipDetails,{run,entry}));
    assert.match(html,/Gate 2 · Cần can thiệp/);
    assert.match(html,/QC video 90\/100/);
    assert.match(html,/gate2-v0/);
    assert.match(html,/gate2-v1/);
    assert.doesNotMatch(html,/foreign/);
});
test("Master Scene reflects server approval only and continuity paths are run-scoped",()=>{
    const stage="runs/run1/versions/gate1-v1/01_blueprint/continuity.json";
    assert.equal(continuityReportPath({...run,title:"fixture",brief:"",mode:"auto",status:"failed",steps:[{
        stepId:"gate1",type:"gate",status:"failed",artifacts:[{path:stage},{path:"runs/foreign/01_blueprint/continuity.json"}],
    }]}),stage);
    const entry=continuityDocument.parse({schemaVersion:1,scenes:[{id:"S06",locationId:"kitchen",inputSha256:digest,needsReview:true,
        master:{status:"needs_qc",path:"runs/foreign/master.jpg"},locks:{cast:[],offscreen:[],props:[]},waiting:["S05"],references:[]}]}).scenes[0];
    const html=renderToStaticMarkup(createElement(ContinuityDetails,{run,entry}));
    assert.match(html,/Chưa duyệt/);
    assert.match(html,/Đang chờ: S05/);
    assert.doesNotMatch(html,/foreign|Đã duyệt/);
});
test("repair buttons have independent server capabilities and only retry the uncertain command",()=>{
    const id="S06";
    const row={id,selected:1,bytes:10,versions:[1],status:"existing",
        actions:{repair_image:{allowed:true},repair_video:{allowed:false,reason:"Gate 1 chưa đạt."}}};
    const render=(uncertain?:{scene:string;action:"repair_image"|"repair_video"})=>renderToStaticMarkup(createElement(SceneRepairButtons,{
        row,id,busy:false,uncertain,onRepair:()=>{},
    }));
    assert.match(render(),/<button[^>]*>Sửa riêng ảnh S06/);
    assert.match(render(),/<button[^>]* disabled=""[^>]*>Quay lại riêng video S06/);
    assert.match(render(),/Gate 1 chưa đạt/);
    assert.match(render({scene:id,action:"repair_image"}),/Kiểm tra lại lệnh · Sửa riêng ảnh S06/);
    assert.match(render({scene:"S05",action:"repair_image"}),/<button[^>]* disabled=""[^>]*>Sửa riêng ảnh S06/);
});
test("repair API posts exactly one scoped action and requires matching acknowledgement",async()=>{
    const fetchBefore=globalThis.fetch;
    const commandId="00000000-0000-4000-8000-000000000001";
    try {
        globalThis.fetch=async (url,init)=>{
            assert.equal(url,"/api/swarm/projects/fixture/runs/run1/scenes");
            assert.equal(init?.method,"POST");
            assert.deepEqual(JSON.parse(String(init?.body)),{commandId,revision:3,scene:"S06",action:"repair_image"});
            return Response.json({ok:true,runId:"run1"});
        };
        await changeSwarmScene("fixture","run1",{commandId,revision:3,scene:"S06",action:"repair_image"});
        globalThis.fetch=async()=>Response.json({ok:true,runId:"foreign"});
        await assert.rejects(changeSwarmScene("fixture","run1",{commandId,revision:3,scene:"S06",action:"repair_video"}));
    } finally { globalThis.fetch=fetchBefore; }
});
test("unsettled clips S04/S05 are not terminal or eligible to repost and do not disable eligible independent S06/S07",()=>{
    const fixture=[["S04","submission_unknown"],["S05","remote_submitted"],["S06","pending"],["S07","pending"]] as const;
    const html=fixture.map(([id,status])=>renderToStaticMarkup(createElement(SceneRepairButtons,{
        id,busy:false,row:{id,status,bytes:0,selected:1,versions:[],actions:{repair_video:{allowed:true}}},onRepair:()=>{},
    })));
    assert.equal(sceneStatus("submission_unknown"),"Chưa xác minh đã gửi");
    assert.equal(sceneStatus("remote_failed"),"Router xác nhận thất bại");
    for(const p of html.slice(0,2))assert.match(p,/<button[^>]* disabled=""[^>]*>Quay lại riêng video/);
    for(const p of html.slice(2))assert.match(p,/<button(?![^>]* disabled="")[^>]*>Quay lại riêng video/);
});
test("ModelTask wait preserves unknown submission binding; only confirmed failure invokes cleanup",async()=>{
    const {initializeStorage}=await import("../src/services/storage/runtime");
    const {createMemoryStorage}=await import("./helpers/storage");
    initializeStorage(createMemoryStorage());
    const {createHttpModels}=await import("../src/services/api/models/http");
    const tasks=createHttpModels().tasks!;
    const before=globalThis.fetch;
    const snapshot={taskId:"local-task",action:"video",status:"interrupted",revision:"1",createdAt:1,updatedAt:2,model:"muse-video",
        code:"MODEL_TASK_INTERRUPTED",recovery:{phase:"paused_unknown",acceptance:"unknown"}};
    let cleanup=0;
    try {
        globalThis.fetch=async(url,init)=>{
            assert.equal(url,"/api/models/task/local-task");
            assert.ok(!init?.method||init.method==="GET");
            return Response.json(snapshot);
        };
        await assert.rejects(tasks.wait("local-task",{onTerminalFailure:()=>cleanup++}),{code:"MODEL_TASK_PAUSED"});
        assert.equal(cleanup,0);
        globalThis.fetch=async()=>Response.json({...snapshot,status:"failed",code:"MODEL_TASK_FAILED",recovery:{phase:"failed",acceptance:"confirmed"}});
        await assert.rejects(tasks.wait("local-task",{onTerminalFailure:()=>cleanup++}),{code:"MODEL_TASK_FAILED"});
        assert.equal(cleanup,1);
    } finally {globalThis.fetch=before}
});
test("recovery explains cause, saved lineage and read-only next step without labeling failure",()=>{
    const html=renderToStaticMarkup(createElement(MediaRecoveryDetails,{kind:"video",
        recovery:{phase:"paused_unknown",category:"network",acceptance:"unknown",hasRouterReceipt:true}}));
    assert.match(html,/Chưa xác minh kết quả/);
    assert.match(html,/Nhóm nguyên nhân: Mạng/);
    assert.match(html,/biên nhận Router của yêu cầu gốc/);
    assert.match(html,/Chỉ đối soát yêu cầu cũ/);
    assert.doesNotMatch(html,/thất bại/);
});
test("sanitized scene recovery locks only the pending kind; reading recovery inventory is GET only",async()=>{
    const previous=globalThis.fetch;
    const row={id:"S04",status:"existing",bytes:0,selected:1,versions:[],
        actions:{repair_image:{allowed:true},repair_video:{allowed:true}},
        recovery:{image:{phase:"paused_unknown",category:"provider",acceptance:"unknown"}}} as const;
    try {
        globalThis.fetch=async(url,init)=>{
            assert.equal(url,"/api/swarm/projects/fixture/runs/run1/scenes");
            assert.ok(!init?.method||init.method==="GET");
            assert.equal(init?.body,undefined);
            return Response.json({revision:3,scenes:[row]});
        };
        const result=await inspectScenes("fixture","run1");
        const parsed=result.scenes[0];
        const html=renderToStaticMarkup(createElement(SceneRepairButtons,{row:parsed,id:parsed.id,busy:false,onRepair:()=>{}}));
        assert.match(html,/<button[^>]* disabled=""[^>]*>Sửa riêng ảnh S04/);
        assert.match(html,/<button(?![^>]* disabled="")[^>]*>Quay lại riêng video S04/);
        const details=renderToStaticMarkup(createElement(MediaRecoveryDetails,{kind:"image",recovery:parsed.recovery!.image!}));
        assert.match(details,/Dịch vụ Muse/);
        assert.match(details,/Chưa xác minh kết quả/);
    } finally {globalThis.fetch=previous}
});
test("pending scene permits scoped reconciliation, not regeneration; skip never renders as passed",()=>{
    const allowed={allowed:true};const forbidden={allowed:false,reason:"Cảnh bắt buộc ở Gate."};
    const row={id:"S06",selected:1,bytes:1,versions:[1],status:"submission_unknown",
        recoveryActions:{video:{reconcile:allowed,regenerate:allowed,skip:forbidden}},
        recovery:{video:{phase:"paused_unknown",acceptance:"unknown",category:"network"}}} as const;
    const html=renderToStaticMarkup(createElement(SceneRecoveryButtons,{row,media:"video",busy:false,onAction:()=>{}}));
    assert.match(html,/<button(?![^>]* disabled="")[^>]*>Đối soát lại/);
    assert.match(html,/<button[^>]* disabled=""[^>]*>Tạo lại có xác nhận/);
    assert.match(html,/<button[^>]* disabled=""[^>]*>Bỏ qua cảnh/);
    assert.match(html,/Cảnh bắt buộc ở Gate/);
    const skipped=renderToStaticMarkup(createElement(SceneRecoveryButtons,{
        row:{...row,skipped:{video:{reason:"Giữ bản gốc",decidedAt:"2026-12-14T00:00:00Z"}}},media:"video",busy:false,onAction:()=>{},
    }));
    assert.match(skipped,/Đã bỏ qua · Không tính là đã hoàn tất hoặc đã đạt Gate/);
    assert.match(skipped,/Giữ bản gốc/);
});
test("reconcile submits no confirmed generation intent, paid actions require explicit reason and scope",async()=>{
    const old=globalThis.fetch;
    const requests:unknown[]=[];
    const base={commandId:"00000000-0000-4000-8000-000000000001",scene:"S06",revision:1,media:"video"} as const;
    try {
        globalThis.fetch=async(url,init)=>{
            assert.equal(url,"/api/swarm/projects/fixture/runs/run1/scenes");
            assert.equal(init?.method,"POST");
            requests.push(JSON.parse(String(init?.body)));
            return Response.json({ok:true,runId:"run1"});
        };
        await changeSwarmScene("fixture","run1",{...base,action:"reconcile"});
        await assert.rejects(changeSwarmScene("fixture","run1",{...base,action:"regenerate"}),/xác nhận/);
        await assert.rejects(changeSwarmScene("fixture","run1",{...base,action:"skip",confirmed:true,reason:" "}),/lý do/);
        await changeSwarmScene("fixture","run1",{...base,action:"regenerate",confirmed:true,reason:"Lỗi hình"});
        assert.deepEqual(requests,[{...base,action:"reconcile"},{...base,action:"regenerate",confirmed:true,reason:"Lỗi hình"}]);
    } finally {globalThis.fetch=old}
});
test("latest confirmed terminal proof enables scoped regeneration; Router success does not pass Gate",()=>{
    const render=(status:"confirmed_failed"|"confirmed_success"|"provider_succeeded_pending_artifact")=>renderToStaticMarkup(createElement(SceneRecoveryButtons,{
        media:"video",busy:false,onAction:()=>{},
        row:{id:"S06",selected:1,bytes:0,versions:[],status:"submission_unknown",
            recoveryActions:{video:{reconcile:{allowed:true},regenerate:{allowed:true},skip:{allowed:true},
                observation:{status,category:"provider",checkedAt:"2026-12-14T00:00:00Z"}}}},
    }));
    const terminal=render("confirmed_failed");
    assert.match(terminal,/<button(?![^>]* disabled="")[^>]*>Tạo lại có xác nhận/);
    assert.match(terminal,/Dịch vụ Muse/);
    const success=render("confirmed_success");
    assert.match(success,/<button[^>]* disabled=""[^>]*>Tạo lại có xác nhận/);
    assert.match(success,/Đã xác minh tệp từ Router.*cần được duyệt qua Gate/);
    const pending=render("provider_succeeded_pending_artifact");
    assert.match(pending,/<button[^>]* disabled=""[^>]*>Tạo lại có xác nhận/);
    assert.match(pending,/Router báo thành công, nhưng chưa xác minh được tệp/);
    assert.doesNotMatch(pending,/Đã xác minh tệp từ Router/);
});