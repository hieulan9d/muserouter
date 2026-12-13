import {useEffect,useRef,useState} from "react";
import * as T from "three";
import {OrbitControls} from "three/examples/jsm/controls/OrbitControls.js";
import type {SwarmAgentDef,SwarmRun} from "@workbench/services/api/swarm";

export default function Office({agents,run,select}:{agents:SwarmAgentDef[];run:SwarmRun|null;select:(id:string)=>void}){
    const host=useRef<HTMLDivElement>(null);
    const [failed,setFailed]=useState(false);
    const state=useRef(run);
    useEffect(()=>{state.current=run},[run]);
    useEffect(()=>{
        const root=host.current;
        if(!root)return;
        let renderer:T.WebGLRenderer;
        try{renderer=new T.WebGLRenderer({antialias:true,alpha:true})}
        catch{setFailed(true);return}
        renderer.setPixelRatio(Math.min(devicePixelRatio,1.5));
        renderer.outputColorSpace=T.SRGBColorSpace;
        const canvas=renderer.domElement;
        root.appendChild(canvas);
        const scene=new T.Scene();
        const camera=new T.OrthographicCamera(-10,10,10,-10,.1,150);
        camera.position.set(9,12,16);
        const controls=new OrbitControls(camera,canvas);
        controls.enableRotate=false;
        controls.minZoom=.7;controls.maxZoom=4;
        controls.mouseButtons.LEFT=T.MOUSE.PAN;
        controls.touches.ONE=T.TOUCH.PAN;
        controls.target.set(0,1,0);controls.update();
        const sun=new T.DirectionalLight(0xffe5bd,2.1);
        sun.position.set(5,11,7);scene.add(sun,new T.HemisphereLight(0xfffaff,0x8583ac,2.0));
        const cube=new T.BoxGeometry(),orb=new T.SphereGeometry(.5,18,12);
        const mats=new Map<string,T.MeshStandardMaterial>();
        const textures:T.CanvasTexture[]=[];
        const labels:T.SpriteMaterial[]=[];
        function block(parent:T.Object3D,color:string,x:number,y:number,z:number,w:number,h:number,d:number,round=false){
            let material=mats.get(color);
            if(!material){material=new T.MeshStandardMaterial({color,roughness:.78});mats.set(color,material)}
            const mesh=new T.Mesh(round?orb:cube,material);
            mesh.position.set(x,y,z);mesh.scale.set(w,h,d);parent.add(mesh);return mesh;
        }
        const cols=Math.max(1,Math.ceil(Math.sqrt(agents.length*1.3))),rows=Math.ceil(agents.length/cols);
        const width=cols*4.2,depth=rows*4.3;
        block(scene,"#367678",0,-.27,0,width+.4,.38,depth+.4);
        block(scene,"#ecdbc5",0,-.07,0,width,.18,depth);
        block(scene,"#96c6bc",0,1,-depth/2,width,.01+2,.16);
        block(scene,"#81b4b1",-width/2,1,0,.16,2,depth);
        for(let i=0;i<cols;i++){
            const x=(i-(cols-1)/2)*4.2;
            block(scene,"#f7f0d8",x,1.35,-depth/2+.12,2.7,1.25,.1);
            block(scene,"#a6d9e7",x,1.35,-depth/2+.2,2.44,1,.1);
            block(scene,"#f7f0d8",x,1.35,-depth/2+.27,.1,1,.06);
        }
        const workers=agents.map((a,i)=>{
            const station=new T.Group();
            station.position.set((i%cols-(cols-1)/2)*4.2,0,(Math.floor(i/cols)-(rows-1)/2)*4.3);
            scene.add(station);
            station.userData.id=a.id;
            const hash=Array.from(a.profile?.avatar?.model||a.id).reduce((v,c)=>(31*v+c.charCodeAt(0))>>>0,0);
            const coat=["#4579af","#c76b5a","#519d89","#9768a4","#be813a","#477899"][hash%6];
            const hair=["#493343","#362e36","#7a4936","#414761"][hash%4];
            block(station,"#c0b39d",0,.04,.1,3.5,.045,2.65,true);
            block(station,"#3a4c64",0,.88,-.73,1.03,1.38,.25,true);
            block(station,"#40506a",0,.32,-.42,.32,.66,.35);
            const head=new T.Group();station.add(head);head.position.set(0,1.88,-.28);
            block(station,coat,0,1.06,-.34,1.02,1.18,.83,true);
            block(head,hair,0,.12,-.09,1.46,1.42,1.38,true);
            block(head,"#ffca9e",0,-.04,.11,1.32,1.22,1.25,true);
            block(head,hair,-.16,.43,.4,1.16,.47,.68,true).rotation.z=.18;
            if(hash%3===0)block(head,hair,.4,.66,-.32,.6,.6,.6,true);
            const hands:T.Mesh[]=[];
            for(const side of [-1,1]){
                block(head,"#37283a",side*.244,-.035,.69,.083,.145,.07,true);
                block(head,"#ee957e",side*.38,-.15,.57,.16,.07,.08,true);
                block(station,coat,side*.48,1,.03,.35,.39,.84,true);
                hands.push(block(station,"#ffca9e",side*.43,1,.39,.29,.28,.33,true));
                block(station,"#84614b",side*1.21,.46,.79,.18,.9,.78);
            }
            block(station,"#b8815c",0,.86,.8,3.03,.18,1.16);
            block(station,"#ecbd86",0,.96,.8,3.05,.08,1.17);
            block(station,"#29394d",0,1.04,.58,1.22,.055,.36);
            block(station,"#324356",0,1.34,1.07,1.32,.8,.09);
            const light=block(station,"#6fd5b7",0,1.35,1.13,.32,.095,.04);
            block(station,"#faf2dc",1.09,1.15,.83,.36,.33,.36);
            block(station,"#518878",1.1,1.46,.83,.48,.48,.48,true);
            const tag=document.createElement("canvas");tag.width=512;tag.height=120;
            const ctx=tag.getContext("2d")!;
            const map=new T.CanvasTexture(tag);map.colorSpace=T.SRGBColorSpace;textures.push(map);
            const material=new T.SpriteMaterial({map,depthTest:false});labels.push(material);
            const label=new T.Sprite(material);label.position.set(0,3.13,0);label.scale.set(3.16,.74,1);
            station.add(label);
            let last="";
            return (t:number)=>{
                const r=state.current;
                const task=r?.steps.find(s=>s.agentId===a.id&&["running","waiting_gate","failed"].includes(s.status));
                const active=task?.status==="running"&&r?.status==="running";
                const status=active?(task?.name||"Đang làm"):task?.status==="waiting_gate"?"Chờ duyệt":task?.status==="failed"?"Cần xử lý":r?.status==="interrupted"?"Dữ liệu đã lưu":"Sẵn sàng";
                const moving=active&&!matchMedia("(prefers-reduced-motion: reduce)").matches;
                head.rotation.y=moving?Math.sin(t*2+i)*.18:0;
                hands.forEach((hand,j)=>{hand.position.y=1.1+(moving?Math.sin(t*12+j*3)*.08:0)});
                light.visible=!!active;
                if(last===status)return;
                last=status;
                ctx.clearRect(0,0,512,120);ctx.fillStyle=active?"#116754":status==="Chờ duyệt"?"#995214":"#253650";
                ctx.beginPath();ctx.roundRect(4,3,504,113,28);ctx.fill();
                ctx.textAlign="center";ctx.fillStyle="white";ctx.font="bold 46px Arial";ctx.fillText(a.name,256,53,470);
                ctx.fillStyle="#e3eef1";ctx.font="34px Arial";ctx.fillText(status.slice(0,28),256,98,470);map.needsUpdate=true;
            };
        });
        const resize=new ResizeObserver(()=>{
            const w=root.clientWidth,h=root.clientHeight;
            if(!w||!h)return;
            const size=Math.max((width*.88+depth*.5+2)*h/w,depth*.53+width*.31+4.5)/2;
            camera.top=size;camera.bottom=-size;camera.right=size*w/h;camera.left=-camera.right;
            camera.updateProjectionMatrix();renderer.setSize(w,h);
        });
        resize.observe(root);
        const ray=new T.Raycaster();
        let down=[0,0];
        canvas.onpointerdown=e=>{down=[e.clientX,e.clientY]};
        canvas.onclick=e=>{
            if(Math.hypot(e.clientX-down[0],e.clientY-down[1])>5)return;
            const r=canvas.getBoundingClientRect();
            ray.setFromCamera(new T.Vector2((e.clientX-r.left)*2/r.width-1,1-(e.clientY-r.top)*2/r.height),camera);
            for(const hit of ray.intersectObjects(scene.children,true)){
                let obj:T.Object3D|null=hit.object;
                while(obj&&!obj.userData.id)obj=obj.parent;
                if(obj){select(obj.userData.id);return}
            }
        };
        let frame=0,previous=-100;
        const draw=(t:number)=>{
            frame=requestAnimationFrame(draw);
            if(t-previous<40)return;
            previous=t;workers.forEach(f=>f(t/1000));renderer.render(scene,camera);
        };
        draw(0);
        return ()=>{
            cancelAnimationFrame(frame);resize.disconnect();controls.dispose();cube.dispose();orb.dispose();
            mats.forEach(m=>m.dispose());labels.forEach(m=>m.dispose());textures.forEach(m=>m.dispose());
            renderer.dispose();canvas.remove();
        };
    },[agents,select]);
    return failed?<p>Máy không hỗ trợ WebGL. Dùng danh sách nhân viên bên dưới.</p>:<div ref={host} className="mb-4 h-[420px] overflow-hidden rounded-xl bg-muted" role="img" aria-label="Văn phòng 3D. Kéo để di chuyển, cuộn để thu phóng. Chọn nhân viên ở phòng hoặc danh sách bên dưới."/>;
}
