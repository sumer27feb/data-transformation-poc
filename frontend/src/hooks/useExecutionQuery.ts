import { useEffect, useRef, useState } from 'react'

interface Query<T> {
  key: string
  value?: T
  loading: boolean
  error?: unknown
  fetchedAt?: number
}

/** Serial GETs only. Abort when selection or visibility changes; keep the last successful
 * same-key value during polling, never another selection's data. */
export function useExecutionQuery<T>(
  key: string,
  active: boolean,
  load: (signal: AbortSignal) => Promise<T>,
  interval?: (data: T | undefined) => number,
  refresh = 0,
): Query<T> {
  const [state, setState] = useState<Query<T>>({key:'',loading:false})
  const latest = useRef({load,interval})
  useEffect(() => {latest.current = {load,interval}}, [load,interval])
  useEffect(() => {
    if (!key || !active) return
    const abort = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    let last: T | undefined
    const run = async () => {
      if (abort.signal.aborted) return
      setState(prev => prev.key === key ? {...prev, loading:true} : {key,loading:true})
      try {
        last = await latest.current.load(abort.signal)
        if (!abort.signal.aborted) setState({key,value:last,loading:false,fetchedAt:Date.now()})
      } catch (error) {
        if (!abort.signal.aborted) setState(prev => prev.key === key ? {...prev,error,loading:false} : {key,error,loading:false})
      } finally {
        const delay = latest.current.interval?.(last)
        if (!abort.signal.aborted && delay && delay > 0) timer = setTimeout(run, delay)
      }
    }
    // Defer first update so StrictMode cleanup cancels the first effect before requesting.
    timer = setTimeout(run,0)
    return () => {abort.abort();clearTimeout(timer)}
  }, [key,active,refresh])
  return state.key === key && key ? state : {key,loading:Boolean(key)}
}
