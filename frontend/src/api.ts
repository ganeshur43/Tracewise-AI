export const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8000'

export async function api<T>(path:string, options:RequestInit={}):Promise<T>{
  const token=localStorage.getItem('tracewise_token')
  const response=await fetch(`${API_BASE}${path}`,{...options,headers:{'Content-Type':'application/json',...(token?{Authorization:`Bearer ${token}`}:{}),...(options.headers||{})}})
  if(!response.ok) throw new Error(`${response.status} ${await response.text()}`)
  return response.json()
}
