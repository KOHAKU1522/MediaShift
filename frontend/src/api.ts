export type Media = { id?: string; name: string; size: number; duration?: number; video: boolean; audio: boolean; height?: number; thumbnail?: string; guidance?: string }
export type Job = { id: string; status: string; progress: number | null; name: string; size: number; duration: number; error?: string; expires?: number }
export type Entry = Job & { format: string; quality: string; date: number }
const base = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')
export const previewSource = (id: string) => base + "/media/" + id + "/preview"
export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message) }
}
export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(base + path, init)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new ApiError(body?.error?.message || 'サーバーと通信できませんでした。', response.status)
  }
  return response.json()
}
export const json = (data: unknown): RequestInit => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })
export const auth = (token: string, method = 'GET'): RequestInit => ({ method, headers: { Authorization: 'Bearer ' + token } })
export async function download(id: string, token: string, name: string) {
  const response = await fetch(base + '/download/' + id, auth(token))
  if (!response.ok) throw new Error('ファイルを取得できませんでした。保存期限をご確認ください。')
  const url = URL.createObjectURL(await response.blob())
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.hidden = true
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}
export function stored<T>(key: string, fallback: T): T {
  try { return JSON.parse(localStorage.getItem(key) ?? 'null') ?? fallback } catch { return fallback }
}
export function save(key: string, value: unknown) {
  try { localStorage.setItem(key, JSON.stringify(value)) } catch { /* Storage may be unavailable. */ }
}
export const bytes = (n: number) => n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.ceil(n / 1024) + ' KB'
export function time(n: number) {
  return Math.floor(n / 60) + ':' + String(Math.floor(n % 60)).padStart(2, '0')
}
