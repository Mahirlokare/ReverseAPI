import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { Button } from '../components/ui/Button'
import { Input } from '../components/ui/Input'
import { Select } from '../components/ui/Select'
import { Card, CardContent } from '../components/ui/Card'
import { Badge } from '../components/ui/Badge'
import { LoadingSpinner } from '../components/ui/LoadingSpinner'
import { formatDate } from '../lib/utils'
import { Search, Globe, ChevronLeft, ChevronRight, Code, X } from 'lucide-react'
import toast from 'react-hot-toast'

interface Endpoint {
  id: string
  name: string
  method: string
  path: string
  full_url: string | null
  host: string | null
  status_code: number | null
  source_website: string | null
  discovered_at: string
  project_id: string
  run_id: string | null
}

interface APIRequestDetail {
  id: string
  headers: Record<string, unknown> | null
  query_params: Record<string, unknown> | null
  body: unknown
  content_type: string | null
}

interface APIResponseDetail {
  id: string
  status_code: number | null
  headers: Record<string, unknown> | null
  body: unknown
  content_type: string | null
  timing_ms: number | null
}

interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

const methodColors: Record<string, 'success' | 'destructive' | 'warning' | 'info' | 'secondary' | 'default'> = {
  GET: 'success',
  POST: 'warning',
  PUT: 'info',
  PATCH: 'info',
  DELETE: 'destructive',
  HEAD: 'secondary',
  OPTIONS: 'secondary',
}

export function EndpointsPage() {
  const [searchParams] = useSearchParams()
  const projectIdFilter = searchParams.get('project_id')
  const runIdFilter = searchParams.get('run_id')
  const [search, setSearch] = useState('')
  const [methodFilter, setMethodFilter] = useState<string>('all')
  const [hostFilter, setHostFilter] = useState<string>('all')
  const [page, setPage] = useState(1)
  const [selectedEndpoint, setSelectedEndpoint] = useState<Endpoint | null>(null)
  const pageSize = 20

  const { data, isLoading } = useQuery({
    queryKey: ['endpoints', { search, method: methodFilter, host: hostFilter, page, projectIdFilter, runIdFilter }],
    queryFn: async () => {
      const params = new URLSearchParams({
        page: page.toString(),
        page_size: pageSize.toString(),
      })
      if (search) params.append('search', search)
      if (methodFilter !== 'all') params.append('method', methodFilter)
      if (hostFilter !== 'all') params.append('host', hostFilter)
      if (projectIdFilter) params.append('project_id', projectIdFilter)
      if (runIdFilter) params.append('run_id', runIdFilter)
      const response = await api.get<PaginatedResponse<Endpoint>>(`/endpoints?${params}`)
      return response.data
    },
  })

  const { data: epRequests, isLoading: reqLoading } = useQuery({
    queryKey: ['endpoints', selectedEndpoint?.id, 'requests'],
    queryFn: async () => {
      const response = await api.get<APIRequestDetail[]>(`/endpoints/${selectedEndpoint!.id}/requests`)
      return response.data
    },
    enabled: !!selectedEndpoint,
  })

  const { data: epResponses, isLoading: resLoading } = useQuery({
    queryKey: ['endpoints', selectedEndpoint?.id, 'responses'],
    queryFn: async () => {
      const response = await api.get<APIResponseDetail[]>(`/endpoints/${selectedEndpoint!.id}/responses`)
      return response.data
    },
    enabled: !!selectedEndpoint,
  })

  const endpoints = data?.items ?? []
  const total = data?.total ?? 0
  const totalPages = data?.total_pages ?? 0

  // Get unique hosts for filter
  const { data: allEndpoints } = useQuery({
    queryKey: ['endpoints', 'all-hosts'],
    queryFn: async () => {
      const response = await api.get<{ items: Endpoint[] }>('/endpoints?page_size=100')
      return response.data.items
    },
    staleTime: 5 * 60 * 1000,
  })

  const hosts = [...new Set((allEndpoints?.map(e => e.host).filter((h): h is string => Boolean(h)) || []))].sort()

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">API Endpoints</h1>
          <p className="text-muted-foreground mt-1">Explore discovered API endpoints and masked request/response samples</p>
        </div>
      </div>

      {/* Search and Filters */}
      <Card>
        <CardContent className="p-4">
          <div className="flex flex-col sm:flex-row gap-4">
            <div className="relative flex-1 max-w-md">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
              <Input
                placeholder="Search endpoints..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="pl-10"
              />
            </div>
            <Select
              value={methodFilter}
              onChange={(e) => setMethodFilter(e.target.value)}
              className="w-full sm:w-40"
            >
              <option value="all">All Methods</option>
              {['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'].map(m => (
                <option key={m} value={m}>{m}</option>
              ))}
            </Select>
            <Select
              value={hostFilter}
              onChange={(e) => setHostFilter(e.target.value)}
              className="w-full sm:w-56"
            >
              <option value="all">All Hosts</option>
              {hosts.map(h => (
                <option key={h} value={h}>{h}</option>
              ))}
            </Select>
          </div>
        </CardContent>
      </Card>

      {/* Endpoints Table */}
      <Card>
        <CardContent className="p-0">
          {isLoading ? (
            <div className="flex items-center justify-center h-64">
              <LoadingSpinner size="lg" />
            </div>
          ) : endpoints.length === 0 ? (
            <div className="text-center py-12">
              <Globe className="mx-auto h-12 w-12 text-muted-foreground/50 mb-4" />
              <h3 className="text-lg font-medium mb-2">No endpoints found</h3>
              <p className="text-muted-foreground mb-4">
                {search || methodFilter !== 'all' || hostFilter !== 'all'
                  ? 'Try adjusting your search or filters'
                  : 'Run a discovery to find API endpoints'}
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-border">
                    <th className="text-left p-4 font-medium text-muted-foreground">Endpoint</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Method</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Path</th>
                    <th className="text-left p-4 font-medium text-muted-foreground hidden md:table-cell">Host</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Status</th>
                    <th className="text-left p-4 font-medium text-muted-foreground hidden lg:table-cell">Source</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Discovered</th>
                    <th className="text-right p-4 font-medium text-muted-foreground">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {endpoints.map((endpoint: Endpoint) => (
                    <tr
                      key={endpoint.id}
                      className="border-b border-border/50 hover:bg-accent/50 transition-colors cursor-pointer"
                      onClick={() => setSelectedEndpoint(endpoint)}
                    >
                      <td className="p-4">
                        <p className="font-medium">{endpoint.name}</p>
                        {endpoint.full_url && (
                          <p className="text-sm text-muted-foreground truncate max-w-xs mt-1">{endpoint.full_url}</p>
                        )}
                      </td>
                      <td className="p-4">
                        <Badge variant={methodColors[endpoint.method] || 'default'}>
                          {endpoint.method}
                        </Badge>
                      </td>
                      <td className="p-4 font-mono text-sm">{endpoint.path}</td>
                      <td className="p-4 hidden md:table-cell text-sm text-muted-foreground truncate max-w-xs">
                        {endpoint.host || '—'}
                      </td>
                      <td className="p-4">
                        {endpoint.status_code ? (
                          <Badge variant={endpoint.status_code >= 200 && endpoint.status_code < 300 ? 'success' : 'destructive'}>
                            {endpoint.status_code}
                          </Badge>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                      </td>
                      <td className="p-4 hidden lg:table-cell text-sm text-muted-foreground truncate max-w-xs">
                        {endpoint.source_website || '—'}
                      </td>
                      <td className="p-4 text-sm text-muted-foreground">{formatDate(endpoint.discovered_at)}</td>
                      <td className="p-4 text-right">
                        <div className="flex items-center justify-end gap-2">
                          <Button variant="ghost" size="icon" asChild onClick={(e) => e.stopPropagation()}>
                            <a href={endpoint.full_url || '#'} target="_blank" rel="noopener noreferrer">
                              <Globe className="h-4 w-4" />
                            </a>
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            onClick={(e) => {
                              e.stopPropagation()
                              navigator.clipboard.writeText(endpoint.path)
                              toast.success('Path copied')
                            }}
                          >
                            <Code className="h-4 w-4" />
                          </Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* Pagination */}
          {totalPages > 1 && (
            <div className="flex items-center justify-between border-t border-border p-4">
              <p className="text-sm text-muted-foreground">
                Showing {(page - 1) * pageSize + 1} to {Math.min(page * pageSize, total)} of {total} endpoints
              </p>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setPage(p => Math.max(1, p - 1))}
                  disabled={page === 1}
                >
                  <ChevronLeft className="h-4 w-4" />
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setPage(p => Math.min(totalPages, p + 1))}
                  disabled={page === totalPages}
                >
                  <ChevronRight className="h-4 w-4" />
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Endpoint Inspector Modal */}
      {selectedEndpoint && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={() => setSelectedEndpoint(null)}>
          <div className="w-full max-w-4xl max-h-[85vh] flex flex-col rounded-xl border border-border bg-background shadow-2xl overflow-hidden" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between border-b border-border px-5 py-4">
              <div className="flex items-center gap-3 min-w-0">
                <Badge variant={methodColors[selectedEndpoint.method] || 'default'}>{selectedEndpoint.method}</Badge>
                <div className="min-w-0">
                  <h2 className="text-base font-semibold font-mono truncate">{selectedEndpoint.path}</h2>
                  <p className="text-xs text-muted-foreground truncate">{selectedEndpoint.full_url || selectedEndpoint.host}</p>
                </div>
              </div>
              <Button variant="ghost" size="icon" onClick={() => setSelectedEndpoint(null)}>
                <X className="h-4 w-4" />
              </Button>
            </div>
            <div className="p-5 overflow-y-auto grid gap-4 md:grid-cols-2 text-xs">
              <div className="space-y-3">
                <h3 className="text-sm font-semibold">Request (Sanitized)</h3>
                {reqLoading ? <LoadingSpinner size="sm" /> : !epRequests?.length ? (
                  <p className="text-muted-foreground">No request samples captured.</p>
                ) : (
                  epRequests.map((req) => (
                    <div key={req.id} className="space-y-2 border border-border rounded-lg p-3">
                      <p className="font-medium text-muted-foreground">Headers</p>
                      <pre className="bg-muted p-2 rounded overflow-x-auto">{JSON.stringify(req.headers || {}, null, 2)}</pre>
                      {req.query_params && Object.keys(req.query_params).length > 0 && (
                        <>
                          <p className="font-medium text-muted-foreground">Query Params</p>
                          <pre className="bg-muted p-2 rounded overflow-x-auto">{JSON.stringify(req.query_params, null, 2)}</pre>
                        </>
                      )}
                      {req.body !== null && req.body !== undefined && (
                        <>
                          <p className="font-medium text-muted-foreground">Body</p>
                          <pre className="bg-muted p-2 rounded overflow-x-auto">{typeof req.body === 'string' ? req.body : JSON.stringify(req.body, null, 2)}</pre>
                        </>
                      )}
                    </div>
                  ))
                )}
              </div>
              <div className="space-y-3">
                <h3 className="text-sm font-semibold">Response (Sanitized)</h3>
                {resLoading ? <LoadingSpinner size="sm" /> : !epResponses?.length ? (
                  <p className="text-muted-foreground">No response samples captured.</p>
                ) : (
                  epResponses.map((res) => (
                    <div key={res.id} className="space-y-2 border border-border rounded-lg p-3">
                      <div className="flex items-center justify-between">
                        <Badge variant={res.status_code && res.status_code >= 200 && res.status_code < 300 ? 'success' : 'destructive'}>
                          {res.status_code ?? '—'}
                        </Badge>
                        {res.timing_ms !== null && <span className="text-muted-foreground">{res.timing_ms} ms</span>}
                      </div>
                      <p className="font-medium text-muted-foreground">Headers</p>
                      <pre className="bg-muted p-2 rounded overflow-x-auto">{JSON.stringify(res.headers || {}, null, 2)}</pre>
                      {res.body !== null && res.body !== undefined && (
                        <>
                          <p className="font-medium text-muted-foreground">Body</p>
                          <pre className="bg-muted p-2 rounded overflow-x-auto max-h-64">{typeof res.body === 'string' ? res.body : JSON.stringify(res.body, null, 2)}</pre>
                        </>
                      )}
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
