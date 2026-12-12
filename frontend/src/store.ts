import { create } from 'zustand'

export type TickService = Record<string, number>
export type Incident = {
  id: string
  detected_at: number
  severity: 'critical' | 'warning'
  status: string
  affected: string[]
  suspects: Array<{service:string; score:number; components:Record<string,number>; evidence:string[]; evidence_id?:string; next_steps:string[]; caveat:string}>
}

type Store = {
  token: string | null
  user: {username:string; role:string} | null
  theme: 'dark' | 'light'
  connected: 'connecting' | 'connected' | 'disconnected'
  services: Record<string, TickService>
  history: Array<{tick:number; services:Record<string,TickService>}>
  truth: {root:string|null; start:number|null; end:number|null; severity:number}|null
  incidents: Incident[]
  alerts: Array<{type:string; tick:number; affected:string[]}>
  currentIncident: Incident|null
  setAuth: (token:string, user:{username:string;role:string})=>void
  logout:()=>void
  setTheme:(theme:'dark'|'light')=>void
  setConnected:(state:'connecting'|'connected'|'disconnected')=>void
  onEvent:(event:Record<string,unknown>)=>void
}

const persistedToken = localStorage.getItem('tracewise_token')
const persistedTheme = (localStorage.getItem('tracewise_theme') as 'dark'|'light') || 'dark'

export const useStore = create<Store>((set,get)=>({
  token:persistedToken,
  user: persistedToken ? {username:'operator',role:'operator'} : null,
  theme:persistedTheme,
  connected:'disconnected',
  services:{}, history:[], truth:null, incidents:[], alerts:[], currentIncident:null,
  setAuth:(token,user)=>{localStorage.setItem('tracewise_token',token);set({token,user})},
  logout:()=>{localStorage.removeItem('tracewise_token');set({token:null,user:null})},
  setTheme:(theme)=>{localStorage.setItem('tracewise_theme',theme);document.documentElement.classList.toggle('dark',theme==='dark');set({theme})},
  setConnected:(connected)=>set({connected}),
  onEvent:(event)=>{
    if(event.type==='scenario.started') set({truth:event.truth as Store['truth'],services:{},history:[],alerts:[],currentIncident:null})
    if(event.type==='scenario.tick') {
      const data=event.services as Record<string,TickService>
      const history=[...get().history,{tick:event.tick as number,services:data}].slice(-300)
      set({services:data,history})
    }
    if(event.type==='scenario.alert') set({alerts:[...get().alerts,{type:'scenario.alert',tick:event.tick as number,affected:event.affected as string[]}].slice(-50)})
    if(event.type==='incident.created') {const incident=event.incident as Incident;set({incidents:[incident,...get().incidents],currentIncident:incident})}
  }
}))
