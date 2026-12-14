import { useRef, useState } from 'react'
import { Scissors, RotateCcw, Play } from 'lucide-react'
import { time } from './api'
export function Trim({ duration, start, end, setStart, setEnd, preview }: {
  duration: number; start: string; end: string; setStart: (value: string) => void; setEnd: (value: string) => void; preview?: () => void
}) {
  const [open, setOpen] = useState(false)
  const details = useRef<HTMLDetailsElement>(null)
  return <details ref={details} onToggle={() => setOpen(Boolean(details.current?.open))} className="trim">
    <summary><Scissors size={17}/>切り抜き <span>{time(Math.max(0, Number(end) - Number(start)))}</span></summary>
    {open && <div className="trim-body">
      <div className="pair">{[['開始', start, setStart], ['終了', end, setEnd]].map(([label, value, update]) =>
        <label key={String(label)}>{String(label)}（秒）
          <input type="number" inputMode="decimal" min="0" max={duration} step="any" value={String(value)} onChange={e => (update as (s: string) => void)(e.target.value)}/>
          <input aria-label={String(label) + '位置'} type="range" min="0" max={duration} step="any" value={Number(value)} onChange={e => (update as (s: string) => void)(e.target.value)}/>
        </label>)}</div>
      <div className="actions"><button type="button" onClick={() => { setStart('0'); setEnd(String(duration)) }}><RotateCcw size={15}/>リセット</button>
      {preview && <button type="button" onClick={preview}><Play size={15}/>範囲を再生</button>}</div>
    </div>}
  </details>
}
