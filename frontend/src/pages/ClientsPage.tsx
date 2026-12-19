import { useMemo, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import Editor from '@monaco-editor/react'
import { api } from '../lib/api'
import { Button } from '../components/ui/Button'
import { Input } from '../components/ui/Input'
import { Select } from '../components/ui/Select'
import { Card, CardContent } from '../components/ui/Card'
import { Badge } from '../components/ui/Badge'
import { LoadingSpinner } from '../components/ui/LoadingSpinner'
import { formatDate, cn } from '../lib/utils'
import {
  Search,
  Code,
  Download,
  ChevronLeft,
  ChevronRight,
  ChevronDown,
  ChevronRight as ChevronFolderRight,
  Folder,
  FolderOpen,
  FileCode2,
  Eye,
  Play,
  Trash2,
  X,
  Copy,
  RefreshCw,
} from 'lucide-react'
import toast from 'react-hot-toast'

interface Client {
  id: string
  name: string
  language: string
  version: string
  file_count: number
  validation_status: string | null
  source_capture_id: string | null
  run_id: string | null
  project_id: string
  ai_provider: string | null
  model: string | null
  created_at: string
  updated_at: string
}

interface ClientFile {
  id: string
  client_id: string
  file_path: string
  file_name: string
  content: string | null
  size: number | null
  mime_type: string | null
  created_at: string
}

interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

interface TreeNode {
  name: string
  path: string
  isDir: boolean
  children: TreeNode[]
  file?: ClientFile
}

const SUPPORTED_LANGUAGES = [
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

const languageColors: Record<string, string> = {
  python: 'bg-blue-500/10 text-blue-500',
  javascript: 'bg-yellow-500/10 text-yellow-500',
  typescript: 'bg-blue-500/10 text-blue-500',
  go: 'bg-cyan-500/10 text-cyan-500',
  java: 'bg-red-500/10 text-red-500',
  csharp: 'bg-purple-500/10 text-purple-500',
  php: 'bg-indigo-500/10 text-indigo-500',
  ruby: 'bg-red-500/10 text-red-500',
  c: 'bg-gray-500/10 text-gray-500',
  powershell: 'bg-blue-500/10 text-blue-500',
}

function getMonacoLanguage(filePath?: string | null): string {
  const ext = (filePath || '').split('.').pop()?.toLowerCase() || ''
  switch (ext) {
    case 'py':
      return 'python'
    case 'ts':
    case 'tsx':
      return 'typescript'
    case 'js':
    case 'jsx':
      return 'javascript'
    case 'json':
      return 'json'
    case 'md':
      return 'markdown'
    case 'go':
      return 'go'
    case 'java':
      return 'java'
    case 'cs':
      return 'csharp'
    case 'php':
      return 'php'
    case 'rb':
      return 'ruby'
    case 'c':
    case 'h':
      return 'c'
    case 'ps1':
      return 'powershell'
    case 'yml':
    case 'yaml':
      return 'yaml'
    case 'sh':
      return 'shell'
    default:
      return 'plaintext'
  }
}

function buildFileTree(files: ClientFile[]): TreeNode[] {
  const root: TreeNode[] = []
  const dirMap = new Map<string, TreeNode>()

  const getOrCreateDir = (dirPath: string, name: string, parentList: TreeNode[]): TreeNode => {
    const existing = dirMap.get(dirPath)
    if (existing) return existing
    const node: TreeNode = { name, path: dirPath, isDir: true, children: [] }
    dirMap.set(dirPath, node)
    parentList.push(node)
    return node
  }

  for (const file of files) {
    const normalized = (file.file_path || file.file_name || 'file.txt').replace(/\\/g, '/').replace(/^\/+/, '')
    const parts = normalized.split('/').filter(Boolean)
    let currentList = root
    let currentPath = ''

    for (let i = 0; i < parts.length; i++) {
      const part = parts[i]
      currentPath = currentPath ? `${currentPath}/${part}` : part
      const isLast = i === parts.length - 1
      if (isLast) {
        currentList.push({ name: part, path: currentPath, isDir: false, children: [], file })
      } else {
        const dirNode = getOrCreateDir(currentPath, part, currentList)
        currentList = dirNode.children
      }
    }
  }

  const sortNodes = (nodes: TreeNode[]): TreeNode[] =>
    nodes
      .sort((a, b) => {
        if (a.isDir !== b.isDir) return a.isDir ? -1 : 1
        return a.name.localeCompare(b.name)
      })
      .map((n) => (n.isDir ? { ...n, children: sortNodes(n.children) } : n))

  return sortNodes(root)
}

export function ClientsPage() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const projectIdFilter = searchParams.get('project_id')
  const runIdFilter = searchParams.get('run_id')
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [languageFilter, setLanguageFilter] = useState<string>('all')
  const [page, setPage] = useState(1)
  const [selectedClient, setSelectedClient] = useState<Client | null>(null)
  const [selectedFileId, setSelectedFileId] = useState<string | null>(null)
  const [collapsedDirs, setCollapsedDirs] = useState<Set<string>>(() => new Set())
  const [engineerLang, setEngineerLang] = useState<string>('python')
  const [execOutput, setExecOutput] = useState<string | null>(null)
  const pageSize = 20

  const { data, isLoading } = useQuery({
    queryKey: ['clients', { search, language: languageFilter, page, projectIdFilter, runIdFilter }],
    queryFn: async () => {
      const params = new URLSearchParams({
        page: page.toString(),
        page_size: pageSize.toString(),
      })
      if (search) params.append('search', search)
      if (languageFilter !== 'all') params.append('language', languageFilter)
      if (projectIdFilter) params.append('project_id', projectIdFilter)
      if (runIdFilter) params.append('run_id', runIdFilter)
      const response = await api.get<PaginatedResponse<Client>>(`/clients?${params}`)
      return response.data
    },
  })

  const { data: previewFiles, isLoading: filesLoading } = useQuery({
    queryKey: ['clients', selectedClient?.id, 'files'],
    queryFn: async () => {
      const response = await api.get<ClientFile[]>(`/clients/${selectedClient!.id}/files`)
      return response.data
    },
    enabled: !!selectedClient,
  })

  const fileTree = useMemo(() => buildFileTree(previewFiles ?? []), [previewFiles])

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.delete(`/clients/${id}`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['clients'] })
      toast.success('Client deleted')
    },
    onError: () => toast.error('Failed to delete client'),
  })

  const engineerMutation = useMutation({
    mutationFn: async ({ captureId, language }: { captureId: string; language: string }) => {
      const res = await api.post(`/captures/${captureId}/engineer?output_language=${encodeURIComponent(language)}`)
      return res.data
    },
    onSuccess: (run: any) => {
      toast.success('Engineer Mode regeneration started!')
      setSelectedClient(null)
      navigate(`/runs/${run.id}`)
    },
    onError: (err: any) => {
      toast.error(err?.response?.data?.detail || 'Failed to start Engineer Mode regeneration')
    },
  })

  const downloadZip = async (client: Client) => {
    try {
      const response = await api.get(`/clients/${client.id}/download`, { responseType: 'blob' })
      const url = window.URL.createObjectURL(new Blob([response.data], { type: 'application/zip' }))
      const link = document.createElement('a')
      link.href = url
      link.download = `${(client.name || 'api-client').replace(/[^A-Za-z0-9._-]/g, '_')}.zip`
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
      toast.success('Client ZIP downloaded')
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Failed to download client ZIP')
    }
  }

  const executeMutation = useMutation({
    mutationFn: async (client: Client) => {
      const filesRes = await api.get<ClientFile[]>(`/clients/${client.id}/files`)
      const files = filesRes.data
      const entryFile =
        files.find((f) => f.file_name === 'example_usage.py' || f.file_name.endsWith('.py')) ||
        files[0]
      if (!entryFile) {
        throw new Error('This client has no files to execute.')
      }
      const res = await api.post(
        `/clients/${client.id}/execute?entry_point=${encodeURIComponent(entryFile.file_name)}`,
        {}
      )
      return res.data
    },
    onSuccess: (execution: any, client) => {
      setSelectedClient(client)
      setExecOutput(execution?.output || `Status: ${execution?.status} (exit ${execution?.exit_code})`)
      toast.success(`Sandbox execution ${execution?.status || 'finished'}`)
    },
    onError: (err: any) => {
      const detail = err?.response?.data?.detail || err?.message || 'Sandbox execution unavailable'
      toast.error(detail)
    },
  })

  const openClientStudio = (client: Client) => {
    setExecOutput(null)
    setSelectedFileId(null)
    setCollapsedDirs(new Set())
    setEngineerLang(client.language || 'python')
    setSelectedClient(client)
  }

  const toggleDir = (dirPath: string) => {
    setCollapsedDirs((prev) => {
      const next = new Set(prev)
      if (next.has(dirPath)) next.delete(dirPath)
      else next.add(dirPath)
      return next
    })
  }

  const clients = data?.items ?? []
  const total = data?.total ?? 0
  const totalPages = data?.total_pages ?? 0

  const activeFile = previewFiles?.find((f) => f.id === selectedFileId) || previewFiles?.[0] || null

  const renderTree = (nodes: TreeNode[], depth = 0): React.ReactNode =>
    nodes.map((node) => {
      if (node.isDir) {
        const isCollapsed = collapsedDirs.has(node.path)
        return (
          <div key={node.path}>
            <button
              type="button"
              onClick={() => toggleDir(node.path)}
              style={{ paddingLeft: `${8 + depth * 12}px` }}
              className="w-full flex items-center gap-1.5 py-1.5 pr-2 rounded text-xs font-medium text-foreground/90 hover:bg-accent transition-colors"
            >
              {isCollapsed ? (
                <ChevronFolderRight className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
              )}
              {isCollapsed ? (
                <Folder className="h-3.5 w-3.5 text-amber-500 shrink-0" />
              ) : (
                <FolderOpen className="h-3.5 w-3.5 text-amber-500 shrink-0" />
              )}
              <span className="truncate">{node.name}</span>
            </button>
            {!isCollapsed && <div>{renderTree(node.children, depth + 1)}</div>}
          </div>
        )
      }
      const file = node.file!
      const isSelected = activeFile?.id === file.id
      return (
        <button
          key={file.id}
          type="button"
          onClick={() => setSelectedFileId(file.id)}
          style={{ paddingLeft: `${22 + depth * 12}px` }}
          className={cn(
            'w-full flex items-center gap-1.5 py-1.5 pr-2 rounded text-xs font-mono transition-colors',
            isSelected ? 'bg-primary text-primary-foreground' : 'hover:bg-accent'
          )}
        >
          <FileCode2 className="h-3.5 w-3.5 shrink-0 opacity-80" />
          <span className="truncate">{node.name}</span>
        </button>
      )
    })

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">Generated Clients</h1>
          <p className="text-muted-foreground mt-1">Preview generated SDKs in Monaco Editor, download ZIPs, or re-engineer from saved captures</p>
        </div>
        <Link to="/projects/new">
          <Button variant="outline">
            <Code className="h-4 w-4 mr-2" />
            Generate New Client
          </Button>
        </Link>
      </div>

      {/* Search and Filters */}
      <Card>
        <CardContent className="p-4">
          <div className="flex flex-col sm:flex-row gap-4">
            <div className="relative flex-1 max-w-md">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
              <Input
                placeholder="Search clients..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="pl-10"
              />
            </div>
            <Select
              value={languageFilter}
              onChange={(e) => setLanguageFilter(e.target.value)}
              className="w-full sm:w-48"
            >
              <option value="all">All Languages</option>
              {Object.keys(languageColors).map((lang) => (
                <option key={lang} value={lang}>
                  {lang.charAt(0).toUpperCase() + lang.slice(1)}
                </option>
              ))}
            </Select>
          </div>
        </CardContent>
      </Card>

      {/* Clients Table */}
      <Card>
        <CardContent className="p-0">
          {isLoading ? (
            <div className="flex items-center justify-center h-64">
              <LoadingSpinner size="lg" />
            </div>
          ) : clients.length === 0 ? (
            <div className="text-center py-12">
              <Code className="mx-auto h-12 w-12 text-muted-foreground/50 mb-4" />
              <h3 className="text-lg font-medium mb-2">No clients generated</h3>
              <p className="text-muted-foreground mb-4">
                {search || languageFilter !== 'all'
                  ? 'Try adjusting your search or filters'
                  : 'Run a discovery to generate API clients'}
              </p>
              <Link to="/projects/new">
                <Button>Start Discovery</Button>
              </Link>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-border">
                    <th className="text-left p-4 font-medium text-muted-foreground">Client</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Language</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Version</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Files</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Validation</th>
                    <th className="text-left p-4 font-medium text-muted-foreground hidden lg:table-cell">AI Provider</th>
                    <th className="text-left p-4 font-medium text-muted-foreground">Created</th>
                    <th className="text-right p-4 font-medium text-muted-foreground">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {clients.map((client: Client) => (
                    <tr
                      key={client.id}
                      className="border-b border-border/50 hover:bg-accent/50 transition-colors cursor-pointer"
                      onClick={() => openClientStudio(client)}
                    >
                      <td className="p-4">
                        <p className="font-medium">{client.name}</p>
                        <p className="text-sm text-muted-foreground">Project: {client.project_id.slice(0, 8)}</p>
                      </td>
                      <td className="p-4">
                        <span className={cn('px-2 py-0.5 rounded text-xs font-medium', languageColors[client.language] || 'bg-muted text-muted-foreground')}>
                          {client.language.charAt(0).toUpperCase() + client.language.slice(1)}
                        </span>
                      </td>
                      <td className="p-4 text-sm text-muted-foreground">{client.version}</td>
                      <td className="p-4 text-sm text-muted-foreground">{client.file_count}</td>
                      <td className="p-4">
                        <Badge
                          variant={
                            client.validation_status === 'passed' ? 'success' :
                            client.validation_status === 'failed' ? 'destructive' :
                            'secondary'
                          }
                        >
                          {client.validation_status || 'Pending'}
                        </Badge>
                      </td>
                      <td className="p-4 hidden lg:table-cell text-sm text-muted-foreground">
                        {client.ai_provider ? `${client.ai_provider}${client.model ? ` (${client.model})` : ''}` : '—'}
                      </td>
                      <td className="p-4 text-sm text-muted-foreground">{formatDate(client.created_at)}</td>
                      <td className="p-4 text-right">
                        <div className="flex items-center justify-end gap-1.5">
                          <Button
                            variant="ghost"
                            size="icon"
                            onClick={(e) => {
                              e.stopPropagation()
                              openClientStudio(client)
                            }}
                            title="Open in Monaco Studio"
                          >
                            <Eye className="h-4 w-4" />
                          </Button>
                          {client.source_capture_id && (
                            <Button
                              variant="ghost"
                              size="icon"
                              onClick={(e) => {
                                e.stopPropagation()
                                engineerMutation.mutate({ captureId: client.source_capture_id!, language: client.language || 'python' })
                              }}
                              title="Re-engineer Client (Engineer Mode)"
                              disabled={engineerMutation.isPending}
                            >
                              <RefreshCw className="h-4 w-4" />
                            </Button>
                          )}
                          <Button
                            variant="ghost"
                            size="icon"
                            onClick={(e) => {
                              e.stopPropagation()
                              downloadZip(client)
                            }}
                            title="Download ZIP"
                          >
                            <Download className="h-4 w-4" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            onClick={(e) => {
                              e.stopPropagation()
                              executeMutation.mutate(client)
                            }}
                            title="Execute Client in Sandbox"
                            disabled={client.validation_status !== 'passed' || executeMutation.isPending}
                          >
                            <Play className="h-4 w-4" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            onClick={(e) => {
                              e.stopPropagation()
                              if (confirm('Delete this client?')) deleteMutation.mutate(client.id)
                            }}
                            title="Delete"
                          >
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
                Showing {(page - 1) * pageSize + 1} to {Math.min(page * pageSize, total)} of {total} clients
              </p>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" onClick={() => setPage((p) => Math.max(1, p - 1))} disabled={page === 1}>
                  <ChevronLeft className="h-4 w-4" />
                </Button>
                <Button variant="outline" size="sm" onClick={() => setPage((p) => Math.min(totalPages, p + 1))} disabled={page === totalPages}>
                  <ChevronRight className="h-4 w-4" />
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Generated Client Studio Modal (File Tree + Monaco Editor + Engineer Mode) */}
      {selectedClient && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-4" onClick={() => setSelectedClient(null)}>
          <div
            className="w-full max-w-6xl h-[86vh] flex flex-col rounded-xl border border-border bg-background shadow-2xl overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
              <div className="min-w-0">
                <h2 className="text-lg font-semibold truncate">{selectedClient.name}</h2>
                <p className="text-xs text-muted-foreground">
                  {selectedClient.language} • v{selectedClient.version} • {selectedClient.file_count} files
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {selectedClient.source_capture_id && (
                  <div className="flex items-center gap-1.5">
                    <Select
                      value={engineerLang}
                      onChange={(e) => setEngineerLang(e.target.value)}
                      className="h-8 w-32 text-xs"
                    >
                      {SUPPORTED_LANGUAGES.map((lang) => (
                        <option key={lang} value={lang}>
                          {lang.charAt(0).toUpperCase() + lang.slice(1)}
                        </option>
                      ))}
                    </Select>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() =>
                        engineerMutation.mutate({
                          captureId: selectedClient.source_capture_id!,
                          language: engineerLang,
                        })
                      }
                      disabled={engineerMutation.isPending}
                    >
                      <RefreshCw className="h-3.5 w-3.5 mr-1.5" />
                      Engineer Mode
                    </Button>
                  </div>
                )}
                <Button variant="outline" size="sm" onClick={() => downloadZip(selectedClient)}>
                  <Download className="h-4 w-4 mr-1" />
                  ZIP
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => executeMutation.mutate(selectedClient)}
                  disabled={selectedClient.validation_status !== 'passed' || executeMutation.isPending}
                >
                  <Play className="h-4 w-4 mr-1" />
                  Run Sandbox
                </Button>
                <Button variant="ghost" size="icon" onClick={() => setSelectedClient(null)}>
                  <X className="h-4 w-4" />
                </Button>
              </div>
            </div>

            {execOutput && (
              <div className="border-b border-border bg-muted/40 px-5 py-3">
                <p className="text-xs font-medium text-muted-foreground mb-1">Sandbox Output</p>
                <pre className="text-xs font-mono whitespace-pre-wrap max-h-28 overflow-y-auto">{execOutput}</pre>
              </div>
            )}

            <div className="flex flex-1 min-h-0 overflow-hidden">
              <div className="w-64 shrink-0 border-r border-border overflow-y-auto p-2.5 bg-muted/20">
                <p className="text-[11px] uppercase tracking-wider font-semibold text-muted-foreground px-2 pb-2">
                  Explorer
                </p>
                {filesLoading ? (
                  <div className="flex justify-center p-4">
                    <LoadingSpinner size="sm" />
                  </div>
                ) : fileTree.length === 0 ? (
                  <p className="text-xs text-muted-foreground px-2">No generated files recorded.</p>
                ) : (
                  <div className="space-y-0.5">{renderTree(fileTree)}</div>
                )}
              </div>

              <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
                <div className="flex items-center justify-between border-b border-border px-4 py-2 bg-muted/10">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="text-xs font-mono text-muted-foreground truncate">
                      {activeFile?.file_path || activeFile?.file_name || 'Select a file'}
                    </span>
                    {activeFile && (
                      <Badge variant="outline" className="text-[10px] uppercase">
                        {getMonacoLanguage(activeFile.file_path || activeFile.file_name)}
                      </Badge>
                    )}
                  </div>
                  {activeFile?.content && (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        navigator.clipboard.writeText(activeFile.content || '')
                        toast.success('Copied file contents')
                      }}
                    >
                      <Copy className="h-3.5 w-3.5 mr-1" />
                      Copy
                    </Button>
                  )}
                </div>

                <div className="flex-1 min-h-0 bg-[#1e1e1e]">
                  {activeFile ? (
                    <Editor
                      height="100%"
                      language={getMonacoLanguage(activeFile.file_path || activeFile.file_name)}
                      value={activeFile.content ?? ''}
                      theme="vs-dark"
                      options={{
                        readOnly: true,
                        minimap: { enabled: false },
                        fontSize: 13,
                        scrollBeyondLastLine: false,
                        wordWrap: 'on',
                        automaticLayout: true,
                        domReadOnly: true,
                      }}
                    />
                  ) : (
                    <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
                      Select a file from the explorer to inspect it.
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
