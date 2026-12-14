import { useEffect, useRef, useState } from 'react'
import { ArrowDownToLine, ArrowRight, AudioLines, Check, Clipboard, Clock3, FileUp, History, Link2, Moon, Settings2, ShieldCheck, Sun, Trash2, X } from 'lucide-react'
import { ApiError, api, auth, bytes, download, json, previewSource, save, stored, time, type Entry, type Job, type Media } from './api'
import { Trim } from './Trim'

const states: Record<string, string> = { reading: 'クリップボード読み取り中', queued: '待機中', uploading: 'アップロード中', fetching: 'メディア取得中', converting: '変換中', completed: '完了', canceled: 'キャンセル', error: 'エラー', expired: '保存期限切れ' }
const settled = ['completed', 'canceled', 'error', 'expired']
const resolutions = ['360', '480', '720', '1080', 'original']
const bitrates = ['128', '192', '256', '320']
const accepted = '.mp4,.mov,.avi,.mkv,.webm,.mp3,.wav,.m4a,.aac,.flac,video/mp4,video/quicktime,audio/mpeg,audio/mp4'

function defaults(media: Media) {
  return {
    format: media.audio ? 'mp3' : 'mp4',
    quality: media.audio ? '192' : videoDefault(media),
    name: media.name.replace(/\.[^.]+$/, '').slice(0, 120),
  }
}

function videoDefault(media: Media) {
  return (media.height ?? 0) >= 720 ? '720' : 'original'
}

export default function App() {
  const [theme, setTheme] = useState(() => stored('ms-theme', 'light'))
  const [tab, setTab] = useState<'url' | 'file'>('url')
  const [settings, setSettings] = useState(false)
  const [url, setUrl] = useState('')
  const [media, setMedia] = useState<Media>()
  const [previewUrl, setPreviewUrl] = useState('')
  const [format, setFormat] = useState('mp3')
  const [quality, setQuality] = useState('192')
  const [name, setName] = useState('')
  const [start, setStart] = useState('0')
  const [end, setEnd] = useState('')
  const [error, setError] = useState('')
  const [stage, setStage] = useState('')
  const [drag, setDrag] = useState(false)
  const [job, setJob] = useState<Job>()
  const [token, setToken] = useState('')
  const [since, setSince] = useState(0)
  const [now, setNow] = useState(Date.now())
  const [history, setHistory] = useState<Entry[]>(() => stored('ms-history', []))
  const fileInput = useRef<HTMLInputElement>(null)
  const urlInput = useRef<HTMLInputElement>(null)
  const player = useRef<HTMLMediaElement | null>(null)
  const previewStop = useRef<number | null>(null)
  const busy = useRef(false)
  const downloadJob = useRef<string | undefined>(undefined)
  const waitingForPaste = useRef(false)
  const processing = !!stage || !!(job && !settled.includes(job.status))
  const validRange = start !== '' && end !== '' && Number(start) >= 0 && Number(end) > Number(start) && Number(end) <= (media?.duration ?? 0)

  useEffect(() => {
    const root = document.documentElement
    root.dataset.theme = theme
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', getComputedStyle(root).getPropertyValue('--bg').trim())
    save('ms-theme', theme)
  }, [theme])
  useEffect(() => save('ms-history', history), [history])
  useEffect(() => () => { if (previewUrl.startsWith("blob:")) URL.revokeObjectURL(previewUrl) }, [previewUrl])
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  useEffect(() => {
    if (!job?.id || !token) return
    if (settled.includes(job.status)) {
      if (downloadJob.current === job.id) {
        downloadJob.current = undefined
        if (job.status === 'completed') {
          void download(job.id, token, job.name).catch(() => {
            setError('自動ダウンロードを開始できませんでした。ダウンロードボタンを押してください。')
          })
        }
      }
      setHistory(items => items.some(item => item.id === job.id)
        ? items.map(item => item.id === job.id ? { ...item, ...job } : item)
        : [{ ...job, format, quality, date: Date.now() }, ...items].slice(0, 50))
      return
    }
    const timer = window.setTimeout(async () => {
      try { setJob(await api<Job>('/jobs/' + job.id, auth(token))); setError('') }
      catch (e) {
        setError(e instanceof Error ? e.message : '通信に失敗しました。')
        setJob(e instanceof ApiError && e.status === 404 ? { ...job, status: 'expired' } : { ...job })
      }
    }, 850)
    return () => clearTimeout(timer)
  }, [job, token, format, quality])

  function clearSource() {
    waitingForPaste.current = false
    setMedia(undefined); setPreviewUrl(''); setJob(undefined); setToken(''); setError('')
  }
  function useMedia(value: Media) {
    const options = defaults(value)
    setMedia(value)
    setFormat(options.format)
    setQuality(options.quality)
    setName(options.name)
    setStart('0'); setEnd(String(value.duration ?? ''))
  }
  async function source(task: () => Promise<Media>, status: string, file?: File, autoDownload = false) {
    if (busy.current || processing) return
    busy.current = true
    clearSource(); setStage(status); setSince(Date.now())
    try {
      const result = await task()
      useMedia(result)
      if (file) setPreviewUrl(URL.createObjectURL(file))
      else if (result.id) setPreviewUrl(previewSource(result.id))
      if (autoDownload && result.id) {
        setStage('queued')
        await startJob(result.id, defaults(result), true)
      }
    } catch (e) { setError((e as Error).message) }
    finally { busy.current = false; setStage('') }
  }
  function quickDownload(pasted?: string) {
    if (busy.current || processing) return
    setTab('url')
    void source(async () => {
      let text = pasted
      if (text === undefined) {
        try { text = await navigator.clipboard.readText() }
        catch {
          waitingForPaste.current = true
          requestAnimationFrame(() => urlInput.current?.focus())
          throw new Error('URL欄を長押しして貼り付けると、変換とダウンロードが始まります。')
        }
      }
      const value = text.trim()
      let parsed: URL
      try { parsed = new URL(value) }
      catch { throw new Error('HTTPS のメディアURLをコピーしてください。') }
      if (parsed.protocol !== 'https:' || parsed.username || parsed.password) {
        throw new Error('HTTPS のメディアURLをコピーしてください。')
      }
      setUrl(value)
      setStage('fetching')
      return api<Media>('/media/info', json({ url: value }))
    }, 'reading', undefined, true)
  }
  function upload(file?: File) {
    if (!file) return
    const data = new FormData()
    data.append('file', file)
    void source(() => api<Media>('/media/upload', { method: 'POST', body: data }), 'uploading', file)
  }
  async function convert() {
    if (!media?.id || !validRange || busy.current || processing) return
    busy.current = true
    setError(''); setStage('queued'); setJob(undefined); setSince(Date.now())
    try {
      await startJob(media.id, { format, quality, name, start: Number(start), end: Number(end) })
    } catch (e) { setError((e as Error).message) }
    finally { busy.current = false; setStage('') }
  }
  async function startJob(mediaId: string, options: { format: string; quality: string; name: string; start?: number; end?: number }, autoDownload = false) {
    const { token: accessToken, ...result } = await api<Job & { token: string }>('/convert', json({ media_id: mediaId, ...options }))
    downloadJob.current = autoDownload ? result.id : undefined
    setToken(accessToken)
    setJob(result)
  }
  async function jobAction(action: () => Promise<unknown>) {
    try { await action() } catch (e) { setError((e as Error).message) }
  }

  const expired = !!(job?.expires && now >= job.expires * 1000)
  const status = stage || (expired && job?.status === 'completed' ? 'expired' : job?.status)
  return <>
    <header><div className="nav"><a href="./" className="brand"><span className="logo"><AudioLines size={22}/></span>Media<span>Shift</span></a>
      <div className="nav-actions">
        <button className="icon" aria-label="テーマ切り替え" title="テーマ切り替え" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>{theme === 'dark' ? <Sun size={19}/> : <Moon size={19}/>}</button>
        <button className="icon" aria-label="設定" title="設定" aria-expanded={settings} onClick={() => setSettings(!settings)}><Settings2 size={19}/></button>
      </div>
      {settings && <div className="settings"><strong>設定</strong><label>外観<select value={theme} onChange={e => setTheme(e.target.value)}><option value="light">ライト</option><option value="dark">ダーク</option></select></label><button disabled={!history.length} onClick={() => setHistory([])}><Trash2 size={15}/>履歴を全件削除</button></div>}
    </div></header>
    <main>
      <section className="hero">
        <button type="button" className="primary quick-download" disabled={processing} onClick={() => quickDownload()}>
          <Clipboard size={20}/>コピーしたURLをダウンロード
        </button>
      </section>
      <section className="workspace" aria-label="メディア変換">
        <div className="tabs" aria-label="入力方式">
          <button aria-pressed={tab === 'url'} disabled={processing} onClick={() => { if (tab !== 'url') clearSource(); setTab('url') }}><Link2 size={18}/>URLから変換</button>
          <button aria-pressed={tab === 'file'} disabled={processing} onClick={() => { if (tab !== 'file') clearSource(); setTab('file') }}><FileUp size={18}/>ファイルから変換</button>
        </div>
        <div className="card-body">
          {tab === 'url' ? <form onSubmit={e => { e.preventDefault(); void source(() => api<Media>('/media/info', json({ url })), 'fetching') }}>
            <label htmlFor="url">メディアのURL</label>
            <div className="url-row"><div className="url-field"><Link2 size={19}/><input ref={urlInput} id="url" type="url" autoCapitalize="none" autoCorrect="off" spellCheck={false} enterKeyHint="go" placeholder="https://..." value={url} disabled={processing} onPaste={e => {
              if (!waitingForPaste.current) return
              e.preventDefault()
              quickDownload(e.clipboardData.getData('text'))
            }} onChange={e => { clearSource(); setUrl(e.target.value) }}/><button type="button" className="icon" aria-label="貼り付け" disabled={processing} onClick={() => void jobAction(async () => {
              if (!navigator.clipboard?.readText) {
                urlInput.current?.focus()
                throw new Error('URL欄を長押しして貼り付けてください。')
              }
              try { const value = await navigator.clipboard.readText(); clearSource(); setUrl(value.trim()) }
              catch { urlInput.current?.focus(); throw new Error('URL欄に直接貼り付けてください。') }
            })}><Clipboard size={17}/></button></div><button className="primary" disabled={!url.trim() || processing}>情報を取得<ArrowRight size={17}/></button></div>
            <p className="hint">取得が許可されたメディアURLを入力してください。</p>
          </form> : <div className={'drop ' + (drag ? 'drag' : '')} onDragOver={e => { e.preventDefault(); if (!processing) setDrag(true) }} onDragLeave={() => setDrag(false)} onDrop={e => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files[0]) }}>
            <FileUp size={30}/><strong>ファイルをドラッグ＆ドロップ</strong>
            <button disabled={processing} onClick={() => fileInput.current?.click()}>ファイルを選択</button>
            <small>MP4 · MOV · AVI · MKV · WEBM · MP3 · WAV · M4A · AAC · FLAC</small>
            <input ref={fileInput} hidden type="file" accept={accepted} onChange={e => { upload(e.target.files?.[0]); e.target.value = '' }}/>
          </div>}
          {media && <section className="media">
            {media.thumbnail && <img className="thumbnail" src={media.thumbnail} alt="メディアのサムネイル" referrerPolicy="no-referrer"/>}
            <strong>{media.name}</strong><p className="hint">{[media.size ? bytes(media.size) : '', media.duration ? time(media.duration) : '再生時間不明', media.height ? media.height + 'p' : ''].filter(Boolean).join(' · ')}</p>
            {media.guidance && <><p>{media.guidance}</p><button onClick={() => { clearSource(); setTab('file') }}><FileUp size={16}/>ファイルから変換</button></>}
            {previewUrl && (media.video ? <video controls playsInline preload="metadata" src={previewUrl} ref={el => { player.current = el }} onTimeUpdate={stopPreview}/> : <audio controls preload="metadata" src={previewUrl} ref={el => { player.current = el }} onTimeUpdate={stopPreview}/>)}
          </section>}
          {media?.id && <fieldset disabled={processing}>
            <div className="pair"><label>出力形式<select value={format} onChange={e => { setFormat(e.target.value); setQuality(e.target.value === 'mp3' ? '192' : videoDefault(media)); setJob(undefined) }}><option value="mp3" disabled={!media.audio}>MP3</option><option value="mp4" disabled={!media.video}>MP4</option></select></label>
            <label>{format === 'mp3' ? '音質' : '画質'}<select value={quality} onChange={e => { setQuality(e.target.value); setJob(undefined) }}>{(format === 'mp3' ? bitrates : resolutions).map(q => <option key={q} value={q} disabled={format === 'mp4' && q !== 'original' && Number(q) > (media.height ?? 0)}>{q === 'original' ? 'オリジナル' : q + (format === 'mp3' ? ' kbps' : 'p')}</option>)}</select></label></div>
            <Trim key={media.id} duration={media.duration ?? 0} start={start} end={end} setStart={setStart} setEnd={setEnd} preview={previewUrl && validRange ? () => {
              const element = player.current
              if (!element) return
              previewStop.current = Number(end); element.currentTime = Number(start)
              void element.play().catch(() => setError('この形式はブラウザーでプレビューできません。'))
            } : undefined}/>
            <label>出力ファイル名<input maxLength={120} value={name} onChange={e => setName(e.target.value)} placeholder="変換ファイル"/></label>
            {!validRange && <p className="error">開始と終了を、再生時間内で指定してください。</p>}
            <button className="primary convert" disabled={!validRange || processing} onClick={() => void convert()}><AudioLines size={18}/>変換を開始</button>
          </fieldset>}
          {status && <div className="status" role="status">
            <div><strong>{states[status]}</strong>{processing && <span>{time(Math.max(0, (now - since) / 1000))}{job?.progress != null && ' · ' + job.progress + '%'}</span>}</div>
            {processing && <progress max={100} value={job?.progress ?? undefined} aria-label="変換の進捗"/>}
            {processing && job && <button onClick={() => void jobAction(async () => { await api<Job>('/jobs/' + job.id + '/cancel', auth(token, 'POST')) })}><X size={15}/>キャンセル</button>}
            {status === 'completed' && job && <button className="primary" onClick={() => void jobAction(() => download(job.id, token, job.name))}><ArrowDownToLine size={17}/>ダウンロード</button>}
            {job?.error && <p className="error">{job.error}</p>}
          </div>}
          {error && <p className="error" role="alert">{error}</p>}
        </div>
      </section>
      <section className="history">
        <div className="section-head"><h2><History size={21}/>最近の変換履歴</h2>{history.length > 0 && <button onClick={() => setHistory([])}><Trash2 size={15}/>全件削除</button>}</div>
        {history.length === 0 ? <div className="empty"><Clock3 size={24}/><p>変換履歴はまだありません</p></div> :
          <ul>{history.map(item => <li key={item.id}><div><strong>{item.name}</strong><small>{item.format.toUpperCase()} · {item.quality === 'original' ? 'オリジナル' : item.quality + (item.format === 'mp3' ? ' kbps' : 'p')} · {time(item.duration)} · {bytes(item.size)} · {new Date(item.date).toLocaleString('ja-JP')}</small><small>{states[item.status]}{item.expires && now >= item.expires * 1000 && item.status === 'completed' ? ' · 保存期限切れ' : ''}</small></div><button className="icon" aria-label={item.name + 'を履歴から削除'} onClick={() => setHistory(list => list.filter(entry => entry.id !== item.id))}><Trash2 size={16}/></button></li>)}</ul>}
        {history.length > 0 && <p className="hint">履歴はこの端末に保存されます。サーバーの保存期限を過ぎたファイルは再ダウンロードできません。</p>}
      </section>
    </main>
    <footer><div><strong>MediaShift</strong><span><ShieldCheck size={15}/>権利者とサービスが許可したメディアのみ変換してください。</span></div></footer>
  </>
  function stopPreview() {
    if (player.current && previewStop.current !== null && player.current.currentTime >= previewStop.current) {
      player.current.pause(); previewStop.current = null
    }
  }
}
