export const shortId = (id: string) => id.slice(0,8)
export const formatDate = (value: string | null) => value ? new Date(value).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'medium'}) : '—'
export function formatBytes(n: number) {
  if (n < 1024) return n.toLocaleString() + ' B'
  if (n < 1024 ** 2) return (n / 1024).toFixed(1) + ' KB'
  if (n < 1024 ** 3) return (n / 1024 ** 2).toFixed(2) + ' MB'
  return (n / 1024 ** 3).toFixed(2) + ' GB'
}
export const count = (n: number) => n.toLocaleString()
