import { useRef, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { Button } from '../components/ui/Button'
import { Input } from '../components/ui/Input'
import { Select } from '../components/ui/Select'
import { Card, CardContent } from '../components/ui/Card'
import { Badge } from '../components/ui/Badge'
import { LoadingSpinner } from '../components/ui/LoadingSpinner'
import { formatDate, formatFileSize } from '../lib/utils'
import { Search, Database, Download, Upload, Trash2, ChevronLeft, ChevronRight, Eye, Code, X } from 'lucide-react'
import toast from 'react-hot-toast'

interface Capture {
  id: string
  file_path: string
  file_size: number | null
  request_count: number
  host_distribution: Record<string, number> | null
  methods_distribution: Record<string, number> | null
  target_domain: string | null
  is_sanitized: boolean
  compatibility_status: string | null
  project_id: string
  run_id: string | null
  created_at: string
  updated_at: string
}

interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

const getBasename = (filePath: string) => filePath.split(/[\\/]/).pop() || filePath

const ENGINEER_LANGUAGES = [
  'python',
  'typescript',
  'javascript',
  'go',
  'java',
  'csharp',
  'php',
  'ruby',
  'c',
  'powershell',
]

export function CapturesPage() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const projectIdFilter = searchParams.get('project_id')
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [uploadProjectId, setUploadProjectId] = useState(projectIdFilter || '')
  const [engineerLanguage, setEngineerLanguage] = useState('python')
  const [selectedCapture, setSelectedCapture] = useState<Capture | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const pageSize = 20

  const { data: projectsData } = useQuery({
    queryKey: ['projects', 'for-capture-upload'],
    queryFn: async () => {
      const response = await api.get<{ items: { id: string; name: string }[] }>('/projects?page_size=50')
      return response.data.items
    },
  })

  const uploadMutation = useMutation({
    mutationFn: async (file: File) => {
      const targetProjectId = uploadProjectId || projectIdFilter || projectsData?.[0]?.id
      if (!targetProjectId) {
        throw new Error('Create a project first before uploading a HAR capture.')
      }
      const formData = new FormData()
      formData.append('project_id', targetProjectId)
      formData.append('file', file)
      return api.post('/captures/upload', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['captures'] })
      queryClient.invalidateQueries({ queryKey: ['endpoints'] })
      toast.success('HAR capture uploaded, filtered, and sanitized')
    },
    onError: (err: any) => {
      toast.error(err?.response?.data?.detail || err?.message || 'Failed to upload HAR file')
    },
  })

  const engineerMutation = useMutation({
    mutationFn: async ({ capture, language }: { capture: Capture; language: string }) => {
      const response = await api.post(`/captures/${capture.id}/engineer?output_language=${encodeURIComponent(language)}`)
      return response.data
    },
    onSuccess: (run: any) => {
      toast.success('Engineer Mode regeneration started!')
      navigate(`/runs/${run.id}`)
    },
    onError: (err: any) => {
      toast.error(err?.response?.data?.detail || 'Failed to start Engineer Mode run')
    },
  })

  const downloadCapture = async (capture: Capture) => {
    try {
      const response = await api.get(`/captures/${capture.id}/download`, { responseType: 'blob' })
      const url = window.URL.createObjectURL(new Blob([response.data], { type: 'application/json' }))
      const link = document.createElement('a')
      link.href = url
      link.download = `capture-${capture.id}.har`
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
      toast.success('Sanitized HAR downloaded')
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Failed to download capture')
    }
  }

  const { data, isLoading } = useQuery({
    queryKey: ['captures', { search, page, projectIdFilter }],
    queryFn: async () => {
      const params = new URLSearchParams({
        page: page.toString(),
        page_size: pageSize.toString(),
      })
      if (search) params.append('search', search)
      if (projectIdFilter) params.append('project_id', projectIdFilter)
      const response = await api.get<PaginatedResponse<Capture>>(`/captures?${params}`)
      return response.data
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.delete(`/captures/${id}`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['captures'] })
      toast.success('Capture deleted')
    },
    onError: () => toast.error('Failed to delete capture'),
  })

  const captures = data?.items ?? []
  const total = data?.total ?? 0
  const totalPages = data?.total_pages ?? 0

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">Captures & HAR</h1>
          <p className="text-muted-foreground mt-1">Manage captured network traffic</p>
        </div>
        <div className="flex flex-wrap gap-2 items-center">
          {projectsData && projectsData.length > 1 && (
            <Select
              value={uploadProjectId || projectIdFilter || projectsData[0]?.id || ''}
              onChange={(e) => setUploadProjectId(e.target.value)}
              className="w-48"
            >
              {projectsData.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </Select>
          )}
          <input
            ref={fileInputRef}
            type="file"
            accept=".har,.json"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0]
              if (file) uploadMutation.mutate(file)
              e.target.value = ''
            }}
          />
          <Button
            variant="outline"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploadMutation.isPending}
          >
            <Upload className="h-4 w-4 mr-2" />
            {uploadMutation.isPending ? 'Uploading...' : 'Import HAR'}
          </Button>
        </div>
      </div>

      {/* Search */}
      <Card>
        <CardContent className="p-4">
          <div className="relative max-w-md">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
            <Input
              placeholder="Search captures..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="pl-10"
            />
          </div>
        </CardContent>
      </Card>

      {/* Captures Table */}
      <Card>
        <CardContent className="p-0">
          {isLoading ? (
            <div className="flex items-center justify-center h-64">
              <LoadingSpinner size="lg" />
            </div>
          ) : captures.length === 0 ? (
            <div className="text-center py-12">
              <Database className="mx-auto h-12 w-12 text-muted-foreground/50 mb-4" />
              <h3 className="text-lg font-medium mb-2">No captures found</h3>
              <p className="text-muted-foreground mb-4">
                {search ? 'Try adjusting your search' : 'Run a discovery or import a HAR file to inspect traffic'}
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-border">
                    <th className="text-left p-4 font-medium text-muted-foreground">Capture</th>
                    <th className="text-left p-4 font-medium text-muted-foreground hidden md:table-cell">Domain</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Requests</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Size</th>
                    <th className="text-left p-4 font-medium text-muted-foreground hidden lg:table-cell">Methods</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Sanitized</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Compatibility</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Date</th>
                    <th className="text-right p-4 font-medium text-muted-foreground">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {captures.map((capture: Capture) => (
                    <tr key={capture.id} className="border-b border-border/50 hover:bg-accent/50 transition-colors">
                      <td className="p-4">
                        <p className="font-medium truncate max-w-xs">{getBasename(capture.file_path)}</p>
                        {capture.run_id && (
                          <p className="text-xs text-muted-foreground">Run: {capture.run_id.slice(0, 8)}</p>
                        )}
                      </td>
                      <td className="p-4 hidden md:table-cell text-sm text-muted-foreground">
                        {capture.target_domain || '—'}
                      </td>
                      <td className="p-4 text-sm text-muted-foreground">{capture.request_count.toLocaleString()}</td>
                      <td className="p-4 text-sm text-muted-foreground">
                        {capture.file_size ? formatFileSize(capture.file_size) : '—'}
                      </td>
                      <td className="p-4 hidden lg:table-cell">
                        {capture.methods_distribution && (
                          <div className="flex gap-1 flex-wrap">
                            {Object.entries(capture.methods_distribution).map(([method, count]) => (
                              <Badge key={method} variant="outline" className="text-xs">{method}: {String(count)}</Badge>
                            ))}
                          </div>
                        )}
                      </td>
                      <td className="p-4">
                        <Badge variant={capture.is_sanitized ? 'success' : 'outline'}>
                          {capture.is_sanitized ? 'Yes' : 'No'}
                        </Badge>
                      </td>
                      <td className="p-4">
                        <Badge variant="outline">{capture.compatibility_status || 'Unknown'}</Badge>
                      </td>
                      <td className="p-4 text-sm text-muted-foreground">{formatDate(capture.created_at)}</td>
                      <td className="p-4 text-right">
                        <div className="flex items-center justify-end gap-2">
                          <Button variant="ghost" size="icon" onClick={() => downloadCapture(capture)} title="Download Sanitized HAR">
                            <Download className="h-4 w-4" />
                          </Button>
                          <Button variant="ghost" size="icon" onClick={() => setSelectedCapture(capture)} title="View Details">
                            <Eye className="h-4 w-4" />
                          </Button>
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => engineerMutation.mutate({ capture, language: engineerLanguage })}
                            title="Regenerate Client in Engineer Mode"
                            disabled={!capture.compatibility_status || capture.compatibility_status === 'incompatible' || engineerMutation.isPending}
                          >
                            <Code className="h-3.5 w-3.5 mr-1" />
                            Engineer Mode
                          </Button>
                          <Button variant="ghost" size="icon" onClick={() => {
                            if (confirm('Delete this capture?')) deleteMutation.mutate(capture.id)
                          }} title="Delete">
                            <Trash2 className="h-4 w-4 text-destructive" />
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
                Showing {(page - 1) * pageSize + 1} to {Math.min(page * pageSize, total)} of {total} captures
              </p>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" onClick={() => setPage(p => Math.max(1, p - 1))} disabled={page === 1}>
                  <ChevronLeft className="h-4 w-4" />
                </Button>
                <Button variant="outline" size="sm" onClick={() => setPage(p => Math.min(totalPages, p + 1))} disabled={page === totalPages}>
                  <ChevronRight className="h-4 w-4" />
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Capture Summary Modal */}
      {selectedCapture && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={() => setSelectedCapture(null)}>
          <div className="w-full max-w-xl rounded-xl border border-border bg-background shadow-2xl overflow-hidden" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between border-b border-border px-5 py-4">
              <div>
                <h2 className="text-lg font-semibold truncate">{getBasename(selectedCapture.file_path)}</h2>
                <p className="text-xs text-muted-foreground">{selectedCapture.target_domain || 'Unknown domain'} • {selectedCapture.request_count} API requests</p>
              </div>
              <Button variant="ghost" size="icon" onClick={() => setSelectedCapture(null)}>
                <X className="h-4 w-4" />
              </Button>
            </div>
            <div className="p-5 space-y-4 text-sm">
              <div>
                <p className="text-muted-foreground mb-1 font-medium">Host Distribution</p>
                <pre className="bg-muted rounded p-3 text-xs overflow-x-auto">{JSON.stringify(selectedCapture.host_distribution || {}, null, 2)}</pre>
              </div>
              <div>
                <p className="text-muted-foreground mb-1 font-medium">Methods Distribution</p>
                <pre className="bg-muted rounded p-3 text-xs overflow-x-auto">{JSON.stringify(selectedCapture.methods_distribution || {}, null, 2)}</pre>
              </div>
              <div className="flex flex-wrap items-center justify-end gap-2 pt-2">
                <Button variant="outline" onClick={() => navigate(`/endpoints?project_id=${selectedCapture.project_id}`)}>
                  View Project Endpoints
                </Button>
                <Select
                  value={engineerLanguage}
                  onChange={(e) => setEngineerLanguage(e.target.value)}
                  className="w-36"
                >
                  {ENGINEER_LANGUAGES.map((lang) => (
                    <option key={lang} value={lang}>
                      {lang.charAt(0).toUpperCase() + lang.slice(1)}
                    </option>
                  ))}
                </Select>
                <Button
                  onClick={() => engineerMutation.mutate({ capture: selectedCapture, language: engineerLanguage })}
                  disabled={engineerMutation.isPending}
                >
                  <Code className="h-4 w-4 mr-2" />
                  Engineer Mode
                </Button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
