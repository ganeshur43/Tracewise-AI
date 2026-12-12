import { beforeEach, describe, expect, it } from 'vitest'
import { useStore } from './store'

beforeEach(() => {
  useStore.setState({services:{},history:[],incidents:[],alerts:[],currentIncident:null,connected:'disconnected'})
})

describe('TraceWise Zustand store', () => {
  it('keeps only 300 live ticks', () => {
    for(let tick=0;tick<320;tick++) useStore.getState().onEvent({type:'scenario.tick',tick,services:{gateway:{p95:tick}}})
    expect(useStore.getState().history).toHaveLength(300)
  })

  it('creates an incident from a WebSocket event', () => {
    useStore.getState().onEvent({type:'incident.created',incident:{id:'INC-1',detected_at:200,severity:'critical',status:'open',affected:['payment'],suspects:[{service:'payment',score:1,components:{A:1,T:1,D:1,E:1},evidence:['test'],next_steps:['inspect'],caveat:'heuristic'}]}})
    expect(useStore.getState().currentIncident?.suspects[0].service).toBe('payment')
  })
})
