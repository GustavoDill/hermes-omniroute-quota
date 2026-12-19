/**
 * OmniRoute Quota — Desktop/Webapp page + status chip.
 * Backend: <hermes home>/plugins/omniroute-quota/dashboard/plugin_api.py (GET /quota).
 * Read-only; no secrets reach the UI.
 */
import {
  Button,
  Codicon,
  EmptyState,
  ErrorState,
  ROUTES_AREA,
  STATUSBAR_AREAS,
  SIDEBAR_NAV_AREA,
  ScrollArea,
  Skeleton,
  Tip,
  haptic,
  host,
  useQuery
} from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { useState } from 'react'

const ID = 'omniroute-quota'
const ROUTE = '/omniroute-quota'
const REFRESH_PAGE_MS = 120_000
const REFRESH_CHIP_MS = 300_000

let rest = null
let forceNext = false

const TONE = {
  red: 'var(--ui-red)',
  orange: 'var(--ui-orange)',
  green: 'var(--ui-green)',
  muted: 'var(--ui-text-tertiary)'
}

function tone(remaining, warn) {
  if (remaining === null || remaining === undefined) return 'muted'
  if (remaining <= warn) return 'red'
  if (remaining <= 30) return 'orange'
  return 'green'
}

const PROVIDER_NAMES = {
  codex: 'OpenAI Codex', 'codex-app-server': 'OpenAI Codex', claude: 'Claude Code', anthropic: 'Anthropic',
  gemini: 'Gemini', 'gemini-cli': 'Gemini CLI', github: 'GitHub Copilot', copilot: 'GitHub Copilot',
  antigravity: 'Antigravity', agy: 'Antigravity', mistral: 'Mistral', glm: 'GLM / Z.ai', kimi: 'Kimi',
  qwen: 'Qwen', cursor: 'Cursor', openrouter: 'OpenRouter', kiro: 'Kiro', xai: 'xAI', groq: 'Groq'
}
function providerName(id) {
  return PROVIDER_NAMES[id] || (id ? id.charAt(0).toUpperCase() + id.slice(1) : 'Unknown')
}

function pct(v) {
  return v === null || v === undefined ? '—' : `${Math.round(v)}%`
}

function resetIn(iso) {
  if (!iso) return null
  const ms = new Date(iso).getTime() - Date.now()
  if (Number.isNaN(ms)) return null
  if (ms <= 0) return 'Resetting now'
  const m = Math.floor(ms / 60000)
  const d = Math.floor(m / 1440)
  const h = Math.floor((m % 1440) / 60)
  return 'Resets in ' + (d ? `${d}d ${h}h` : h ? `${h}h ${m % 60}m` : `${m}m`)
}

function fmtTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString()
}

function useQuota(intervalMs) {
  return useQuery({
    queryKey: [ID, 'quota'],
    queryFn: () => {
      const refresh = forceNext
      forceNext = false
      return rest(refresh ? '/quota?refresh=1' : '/quota', { timeoutMs: 30_000 })
    },
    refetchInterval: intervalMs,
    refetchOnWindowFocus: true,
    staleTime: 30_000,
    retry: 1
  })
}

function Bar({ remaining, color }) {
  return jsx('div', {
    className: 'h-1.5 w-full overflow-hidden rounded-[3px]',
    style: { background: 'var(--ui-stroke-secondary)' },
    children: jsx('div', {
      className: 'h-full rounded-[3px]',
      style: { width: `${Math.max(0, Math.min(100, Math.round(remaining)))}%`, background: color }
    })
  })
}

function Window({ w, warn }) {
  const color = TONE[tone(w.remaining_pct, warn)]
  const reset = resetIn(w.reset_at)
  const counts = w.total ? `${Math.round(w.used)} / ${Math.round(w.total)} used` : null
  return jsxs('div', {
    className: 'flex flex-col gap-1.5 text-xs',
    children: [
      jsxs('div', {
        className: 'flex items-baseline justify-between gap-2',
        children: [
          jsx('span', { className: 'text-(--ui-text-secondary)', children: w.name }),
          jsx('span', { className: 'font-semibold tabular-nums', style: { color }, children: `${pct(w.remaining_pct)} left` })
        ]
      }),
      jsx(Bar, { remaining: w.remaining_pct, color }),
      reset || counts
        ? jsx('div', {
            className: 'text-[0.6875rem] text-(--ui-text-quaternary)',
            title: fmtTime(w.reset_at) || undefined,
            children: [reset, w.reset_at ? fmtTime(w.reset_at) : null, counts].filter(Boolean).join(' · ')
          })
        : null
    ]
  })
}

function ProviderCard({ p, warn }) {
  const low = p.lowest_remaining_pct !== null && p.lowest_remaining_pct <= warn
  return jsxs('div', {
    className: 'flex flex-col gap-3 rounded-[8px] border p-3',
    style: { borderColor: low ? 'var(--ui-red)' : 'var(--ui-stroke-secondary)' },
    children: [
      jsxs('div', {
        className: 'flex items-center justify-between gap-2',
        children: [
          jsxs('div', {
            className: 'flex min-w-0 flex-col',
            children: [
              jsx('span', { className: 'truncate text-sm font-medium', children: providerName(p.provider) }),
              p.label && p.label !== p.provider
                ? jsx('span', { className: 'truncate text-[0.6875rem] text-(--ui-text-tertiary)', children: p.label })
                : null
            ]
          }),
          jsxs('div', {
            className: 'flex shrink-0 items-center gap-1.5 text-[0.6875rem] text-(--ui-text-tertiary)',
            children: [
              p.stale ? jsx('span', { title: 'OmniRoute served an older snapshot', children: 'stale' }) : null,
              p.plan ? jsx('span', { className: 'rounded-[4px] border px-1.5 py-0.5', style: { borderColor: 'var(--ui-stroke-secondary)' }, children: String(p.plan) }) : null,
              low ? jsx(Codicon, { name: 'warning', style: { color: 'var(--ui-red)' } }) : null
            ]
          })
        ]
      }),
      ...p.windows.map((w, i) => jsx(Window, { w, warn }, i))
    ]
  })
}

function Summary({ providers, warn }) {
  const total = providers.length
  const noData = providers.filter(p => p.lowest_remaining_pct === null).length
  const exhausted = providers.filter(p => p.lowest_remaining_pct !== null && p.lowest_remaining_pct <= 0).length
  const low = providers.filter(p => p.lowest_remaining_pct !== null && p.lowest_remaining_pct > 0 && p.lowest_remaining_pct <= warn).length
  const ok = total - noData - exhausted - low
  const cell = (label, value, color) =>
    jsxs('div', {
      className: 'flex flex-col rounded-[8px] border px-3 py-2',
      style: { borderColor: 'var(--ui-stroke-secondary)' },
      children: [
        jsx('span', { className: 'text-[0.6875rem] text-(--ui-text-quaternary)', children: label }),
        jsx('span', { className: 'text-lg font-semibold tabular-nums', style: color ? { color } : undefined, children: value })
      ]
    })
  return jsxs('div', {
    className: 'grid gap-2',
    style: { gridTemplateColumns: 'repeat(auto-fill, minmax(110px, 1fr))' },
    children: [
      cell('Accounts', total),
      cell('Available', ok, TONE.green),
      cell(`Low (≤${warn}%)`, low, low ? TONE.orange : undefined),
      cell('Exhausted', exhausted, exhausted ? TONE.red : undefined),
      cell('No data', noData)
    ]
  })
}

function KeyPanel({ data, warn }) {
  const key = data.key
  if (!key) return null
  const cost = key.cost || {}
  const money = v => (v === null || v === undefined ? '—' : `$${Number(v).toFixed(2)}`)
  const stat = (label, value) =>
    jsxs('div', {
      className: 'flex flex-col',
      children: [
        jsx('span', { className: 'text-[0.6875rem] text-(--ui-text-quaternary)', children: label }),
        jsx('span', { className: 'text-sm tabular-nums', children: value })
      ]
    })
  return jsxs('div', {
    className: 'flex flex-col gap-3 rounded-[8px] border p-3',
    style: { borderColor: 'var(--ui-stroke-secondary)' },
    children: [
      jsx('div', { className: 'text-sm font-medium', children: `API key · ${key.name || 'unnamed'}` }),
      jsxs('div', {
        className: 'grid gap-3',
        style: { gridTemplateColumns: 'repeat(auto-fill, minmax(120px, 1fr))' },
        children: [
          stat('This month', cost.limitUsd ? `${money(cost.usedUsd)} / ${money(cost.limitUsd)}` : money(cost.usedUsd)),
          stat('Today', `${money(key.daily?.costUsd)} · ${key.daily?.requests ?? 0} req`),
          stat('This week', `${money(key.weekly?.costUsd)} · ${key.weekly?.requests ?? 0} req`),
          stat('Tokens (month)', key.tokens_month ? Number(key.tokens_month).toLocaleString() : '—')
        ]
      }),
      ...(data.key_limits || []).map((lim, i) =>
        jsx(Window, { w: { name: lim.name, remaining_pct: lim.remaining_pct, reset_at: lim.reset_at, used: lim.used, total: lim.limit }, warn }, `l${i}`)
      )
    ]
  })
}

function Header({ data, isFetching, onRefresh }) {
  const n = (data?.providers || []).filter(p => p.windows.length).length
  const bits = data
    ? [data.base_url, `${n} with quota`, `warn ≤ ${data.warn_percent}%`, data.fetched_at ? `updated ${new Date(data.fetched_at).toLocaleTimeString()}` : null]
    : []
  return jsxs('div', {
    className: 'flex items-center justify-between gap-2',
    children: [
      jsxs('div', {
        className: 'flex min-w-0 flex-col',
        children: [
          jsx('span', { className: 'text-base font-semibold', children: 'OmniRoute Quota' }),
          jsx('span', { className: 'truncate text-[0.6875rem] text-(--ui-text-quaternary)', children: bits.filter(Boolean).join(' · ') })
        ]
      }),
      jsx(Button, {
        variant: 'secondary',
        size: 'sm',
        disabled: isFetching,
        onClick: () => { haptic('tap'); onRefresh() },
        children: jsxs('span', { className: 'flex items-center gap-1', children: [jsx(Codicon, { name: 'refresh' }), isFetching ? 'Refreshing…' : 'Refresh'] })
      })
    ]
  })
}

function QuotaPage() {
  const { data, error, isFetching, refetch } = useQuota(REFRESH_PAGE_MS)
  const [filter, setFilter] = useState('all')
  const onRefresh = () => { forceNext = true; refetch() }
  const header = jsx(Header, { data, isFetching, onRefresh })

  if (error && !data) {
    return jsxs('div', {
      className: 'flex flex-col gap-3 p-4',
      children: [header, jsx(ErrorState, {
        title: 'Could not load OmniRoute quota',
        description: 'The plugin backend did not answer. Make sure "omniroute-quota" is in plugins.enabled and restart the Hermes gateway.',
        children: jsx(Button, { variant: 'secondary', onClick: () => refetch(), children: 'Retry' })
      })]
    })
  }
  if (!data) {
    return jsxs('div', {
      className: 'flex flex-col gap-3 p-4',
      children: [header, jsx(Skeleton, { className: 'h-24 w-full' }), jsx(Skeleton, { className: 'h-24 w-full' })]
    })
  }
  const warn = data.warn_percent ?? 10
  const withQuota = (data.providers || []).filter(p => p.windows.length)
  const without = (data.providers || []).filter(p => !p.windows.length)
  const low = data.low || []
  const groupMap = {}
  for (const p of withQuota) (groupMap[p.provider] = groupMap[p.provider] || []).push(p)
  const groups = Object.entries(groupMap).sort((a, b) => providerName(a[0]).localeCompare(providerName(b[0])))

  return jsx(ScrollArea, {
    className: 'h-full',
    children: jsxs('div', {
      className: 'flex flex-col gap-4 p-4',
      children: [
        header,
        low.length
          ? jsxs('div', {
              className: 'flex flex-col gap-1 rounded-[8px] border p-3 text-xs',
              style: { borderColor: 'var(--ui-red)' },
              children: [
                jsxs('span', { className: 'flex items-center gap-1.5 font-medium', style: { color: 'var(--ui-red)' }, children: [jsx(Codicon, { name: 'warning' }), `Below ${warn}% remaining`] }),
                ...low.map((x, i) => jsx('span', { className: 'text-(--ui-text-secondary)', children: `${x.provider}${x.account && x.account !== x.provider ? ` (${x.account})` : ''} — ${x.window}: ${pct(x.remaining_pct)} left${x.reset_at ? ` · ${resetIn(x.reset_at)}` : ''}` }))
              ]
            })
          : null,
        ...(data.problems || []).map((msg, i) =>
          jsxs('div', {
            className: 'flex items-start gap-1.5 rounded-[8px] border p-3 text-xs text-(--ui-text-secondary)',
            style: { borderColor: 'var(--ui-orange)' },
            children: [jsx(Codicon, { name: 'info', style: { color: 'var(--ui-orange)' } }), jsx('span', { children: msg })]
          })
        ),
        withQuota.length ? jsx(Summary, { providers: data.providers || [], warn }) : null,
        groups.length > 1
          ? jsx('div', {
              className: 'flex flex-wrap gap-1.5',
              children: ['all', ...groups.map(g => g[0])].map(id =>
                jsx(Button, {
                  size: 'sm', variant: filter === id ? 'default' : 'secondary',
                  onClick: () => setFilter(id),
                  children: id === 'all' ? 'All providers' : providerName(id)
                }, id)
              )
            })
          : null,
        ...groups.filter(g => filter === 'all' || g[0] === filter).map(([id, list]) =>
          jsxs('section', {
            className: 'flex flex-col gap-2',
            children: [
              jsxs('div', {
                className: 'flex items-baseline gap-2 border-b pb-1',
                style: { borderColor: 'var(--ui-stroke-secondary)' },
                children: [
                  jsx('span', { className: 'text-sm font-semibold', children: providerName(id) }),
                  jsx('span', { className: 'text-[0.6875rem] text-(--ui-text-quaternary)', children: `${list.length} account${list.length === 1 ? '' : 's'}` })
                ]
              }),
              jsx('div', {
                className: 'grid gap-3',
                style: { gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))' },
                children: list.map((p, i) => jsx(ProviderCard, { p, warn }, p.connection_id || i))
              })
            ]
          }, id)
        ),
        !withQuota.length && !(data.problems || []).length
          ? jsx(EmptyState, { title: 'No provider quota yet', description: 'OmniRoute has no cached quota windows for its connections.' })
          : null,
        without.length
          ? jsxs('div', {
              className: 'flex flex-col gap-1',
              children: [
                jsx('div', { className: 'text-[0.6875rem] font-semibold uppercase tracking-wider text-(--ui-text-quaternary)', children: 'No live quota' }),
                ...without.map((p, i) => jsx('div', { className: 'text-xs text-(--ui-text-tertiary)', children: `${p.provider}${p.label !== p.provider ? ` · ${p.label}` : ''} — ${p.reason || 'no data'}` }))
              ]
            })
          : null,
        jsx(KeyPanel, { data, warn })
      ]
    })
  })
}

function Chip() {
  const { data, error } = useQuota(REFRESH_CHIP_MS)
  const warn = data?.warn_percent ?? 10
  const all = (data?.providers || []).filter(p => p.lowest_remaining_pct !== null)
  const worst = all.reduce((a, p) => (a === null || p.lowest_remaining_pct < a.lowest_remaining_pct ? p : a), null)
  const label = worst ? `OR ${worst.provider} ${pct(worst.lowest_remaining_pct)}` : 'OR quota'
  const color = error || !worst ? TONE.muted : TONE[tone(worst.lowest_remaining_pct, warn)]
  return jsx(Tip, {
    label: worst ? `Lowest OmniRoute window: ${worst.provider} ${pct(worst.lowest_remaining_pct)} left` : 'OmniRoute quota',
    children: jsxs('button', {
      type: 'button',
      className: 'inline-flex h-full items-center gap-1 px-1.5 text-[0.6875rem] text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover) hover:text-foreground',
      onClick: () => { haptic('tap'); host.navigate(ROUTE) },
      children: [jsx('span', { className: 'inline-block size-1.5 rounded-full', style: { background: color } }), jsx('span', { children: label })]
    })
  })
}

export default {
  id: ID,
  name: 'OmniRoute Quota',
  register(ctx) {
    rest = ctx.rest
    ctx.register({ id: 'page', area: ROUTES_AREA, data: { path: ROUTE }, render: () => jsx(QuotaPage, {}) })
    ctx.register({ id: 'nav', area: SIDEBAR_NAV_AREA, data: { path: ROUTE, label: 'OmniRoute Quota', codicon: 'dashboard' } })
    ctx.register({ id: 'chip', area: STATUSBAR_AREAS.right, order: 126, render: () => jsx(Chip, {}) })
  }
}
