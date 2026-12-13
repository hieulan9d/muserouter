// A Python media/production stage owns one complete worker group (up to five).
export type Lane = "agent" | "media" | "script" | "gate";
type Ticket = { signal:AbortSignal; priority:number; enter:()=>void };
export class WorkLane {
    private waiting:Ticket[]=[];
    private active=0;
    constructor(private capacity:number) {}
    private dispatch(){
        while(this.active<this.capacity && this.waiting.length){
            const ticket=this.waiting.shift()!;
            if(ticket.signal.aborted)continue;
            this.active++;
            ticket.enter();
        }
    }
    acquire(signal:AbortSignal,priority=0){
        return new Promise<()=>void>((resolve,reject)=>{
            signal.throwIfAborted();
            const cancel=()=>{
                this.waiting=this.waiting.filter(x=>x!==ticket);
                reject(new Error("Đã hủy lượt chờ"));
            };
            const ticket:Ticket={signal,priority,enter:()=>{
                signal.removeEventListener("abort",cancel);
                let used=false;
                resolve(()=>{if(!used){used=true;this.active--;this.dispatch();}});
            }};
            this.waiting.push(ticket);
            this.waiting.sort((a,b)=>b.priority-a.priority);
            signal.addEventListener("abort",cancel,{once:true});
            this.dispatch();
        });
    }
}
const chat=new WorkLane(2);
export const lanes:Record<Lane,WorkLane>={agent:chat,gate:chat,media:new WorkLane(1),script:new WorkLane(1)};
