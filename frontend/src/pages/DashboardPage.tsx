import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import SpotlightCard from '../components/SpotlightCard'
import { Card, CardHeader, CardTitle, CardContent } from '../components/ui/Card'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { LoadingSpinner } from '../components/ui/LoadingSpinner'
import { formatDuration, cn } from '../lib/utils'
import {
  FolderKanban,
  PlayCircle,
  CheckCircle,
  XCircle,
  Clock,
  Globe,
  Code,
  Database,
  ArrowUpRight,
  Plus,
  Upload,
} from 'lucide-react'

interface Project {
  id: string
  name: string
  target_website: string
  status: string
  run_count: number
  endpoint_count: number
  client_count: number
  last_activity_at: string | null
  created_at: string
}

interface Run {
  id: string
  project_id: string
  target_url: string
  task: string
  status: string
  mode: string
  created_at: string
  finished_at: string | null
  duration_seconds: number | null
}

interface Stats {
  total_projects: number
  total_runs: number
  successful_runs: number
  failed_runs: number
  running_jobs: number
  total_endpoints: number
  total_clients: number
  total_captures: number
}

const ACTIVE_STATUSES = new Set([
  'queued',
  'initializing',
  'browser_starting',
  'navigating',
  'interacting',
  'capturing_traffic',
  'analyzing_requests',
  'generating_client',
  'validating_output',
  'running',
])

export function DashboardPage() {
  const navigate = useNavigate()

  const { data: stats, isLoading: statsLoading } = useQuery({
    queryKey: ['stats'],
    queryFn: async () => {
      const response = await api.get<Stats>('/health/stats')
      return response.data
    },
  })

  const { data: recentProjects, isLoading: projectsLoading } = useQuery({
    queryKey: ['projects', 'recent'],
    queryFn: async () => {
      const response = await api.get<{ items: Project[] }>('/projects?page_size=5')
      return response.data.items
    },
  })

  const { data: recentRuns, isLoading: runsLoading } = useQuery({
    queryKey: ['runs', 'recent'],
    queryFn: async () => {
      const response = await api.get<{ items: Run[] }>('/runs?page_size=10')
      return response.data.items
    },
  })

  const successRate = stats?.total_runs
    ? `${Math.round((stats.successful_runs / stats.total_runs) * 100)}%`
    : '0%'

  const statCards = [
    {
      name: 'Total Projects',
      value: stats?.total_projects ?? 0,
      icon: FolderKanban,
      color: 'text-sky-500',
      bgColor: 'bg-sky-500/10 ring-1 ring-sky-500/20',
      sub: `${stats?.total_endpoints ?? 0} endpoints discovered`,
    },
    {
      name: 'Discovery Runs',
      value: stats?.total_runs ?? 0,
      icon: PlayCircle,
      color: 'text-indigo-500',
      bgColor: 'bg-indigo-500/10 ring-1 ring-indigo-500/20',
      sub: `${stats?.total_captures ?? 0} sanitized captures`,
    },
    {
      name: 'Success Rate',
      value: successRate,
      icon: CheckCircle,
      color: 'text-emerald-500',
      bgColor: 'bg-emerald-500/10 ring-1 ring-emerald-500/20',
      sub: `${stats?.successful_runs ?? 0} passed • ${stats?.failed_runs ?? 0} failed`,
    },
    {
      name: 'Active Jobs',
      value: stats?.running_jobs ?? 0,
      icon: Clock,
      color: 'text-amber-500',
      bgColor: 'bg-amber-500/10 ring-1 ring-amber-500/20',
      sub: stats?.running_jobs ? 'Running now' : 'Idle',
    },
  ]

  if (statsLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <LoadingSpinner size="lg" />
      </div>
    )
  }

  return (
    <div className="space-y-6">
      {/* Hero Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">Dashboard</h1>
          <p className="text-muted-foreground mt-1 text-sm">
            Real-time overview of your API discovery runs, sanitized HAR captures, and generated SDKs
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link to="/captures">
            <Button variant="outline" size="sm">
              <Upload className="h-4 w-4 mr-1.5" />
              Import HAR
            </Button>
          </Link>
          <Link to="/projects/new">
            <Button size="sm">
              <Plus className="h-4 w-4 mr-1.5" />
              New Discovery
            </Button>
          </Link>
        </div>
      </div>

      {/* Primary KPI Grid */}
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        {statCards.map((stat) => (
          <SpotlightCard
            key={stat.name}
            spotlightColor="hsl(var(--primary) / 0.45)"
            intensity={0.22}
            borderGlow={0.75}
            spotlightSize={220}
            className="rounded-xl p-5"
            style={
              {
                '--spotlight-card-surface': 'hsl(var(--card) / 0.92)',
                '--spotlight-card-border': 'hsl(var(--border) / 0.85)',
              } as React.CSSProperties
            }
          >
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="text-xs font-medium uppercase tracking-wider text-muted-foreground">{stat.name}</p>
                <p className="text-3xl font-bold tracking-tight mt-2 tabular-nums">{stat.value}</p>
                <p className="text-xs text-muted-foreground mt-1.5 flex items-center gap-1">
                  <ArrowUpRight className="h-3 w-3 shrink-0" />
                  <span className="truncate">{stat.sub}</span>
                </p>
              </div>
              <div className={cn('p-2.5 rounded-xl shrink-0', stat.bgColor)}>
                <stat.icon className={cn('h-5 w-5', stat.color)} />
              </div>
            </div>
          </SpotlightCard>
        ))}
      </div>

      {/* Recent Activity */}
      <div className="grid gap-4 lg:grid-cols-2">
        {/* Recent Projects */}
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-4">
            <CardTitle>Recent Projects</CardTitle>
            <Link to="/projects" className="text-xs font-medium text-primary hover:underline">
              View all
            </Link>
          </CardHeader>
          <CardContent>
            {projectsLoading ? (
              <div className="flex items-center justify-center py-8">
                <LoadingSpinner />
              </div>
            ) : recentProjects?.length === 0 ? (
              <div className="text-center py-10 text-muted-foreground">
                <FolderKanban className="mx-auto h-10 w-10 text-muted-foreground/40 mb-3" />
                <p className="text-sm font-medium text-foreground">No projects yet</p>
                <p className="text-xs mt-1">Launch a discovery session to start mapping APIs.</p>
                <Link to="/projects/new" className="inline-block mt-4">
                  <Button size="sm">Create first project</Button>
                </Link>
              </div>
            ) : (
              <div className="space-y-2">
                {recentProjects?.map((project: Project) => (
                  <button
                    type="button"
                    key={project.id}
                    className="w-full text-left flex items-center justify-between p-3 rounded-lg border border-transparent hover:border-border/75 hover:bg-accent/60 transition-all"
                    onClick={() => navigate(`/projects/${project.id}`)}
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="h-9 w-9 rounded-lg bg-primary/10 ring-1 ring-primary/20 flex items-center justify-center shrink-0">
                        <FolderKanban className="h-4 w-4 text-primary" />
                      </div>
                      <div className="min-w-0">
                        <p className="font-medium text-sm truncate">{project.name}</p>
                        <p className="text-xs text-muted-foreground truncate font-mono">{project.target_website}</p>
                      </div>
                    </div>
                    <div className="flex items-center gap-2 shrink-0 ml-2">
                      <Badge variant={project.status === 'active' ? 'success' : 'secondary'}>
                        {project.status}
                      </Badge>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Recent Runs */}
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-4">
            <CardTitle>Recent Runs</CardTitle>
            <Link to="/runs" className="text-xs font-medium text-primary hover:underline">
              History
            </Link>
          </CardHeader>
          <CardContent>
            {runsLoading ? (
              <div className="flex items-center justify-center py-8">
                <LoadingSpinner />
              </div>
            ) : recentRuns?.length === 0 ? (
              <div className="text-center py-10 text-muted-foreground">
                <PlayCircle className="mx-auto h-10 w-10 text-muted-foreground/40 mb-3" />
                <p className="text-sm font-medium text-foreground">No runs yet</p>
                <p className="text-xs mt-1">Run your first target URL to inspect live events.</p>
                <Link to="/projects/new" className="inline-block mt-4">
                  <Button size="sm" variant="outline">Start discovery</Button>
                </Link>
              </div>
            ) : (
              <div className="space-y-2">
                {recentRuns?.map((run: Run) => {
                  const isActive = ACTIVE_STATUSES.has(run.status)
                  return (
                    <button
                      type="button"
                      key={run.id}
                      className="w-full text-left flex items-center justify-between p-3 rounded-lg border border-transparent hover:border-border/75 hover:bg-accent/60 transition-all"
                      onClick={() => navigate(`/runs/${run.id}`)}
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <div
                          className={cn(
                            'h-9 w-9 rounded-lg flex items-center justify-center shrink-0',
                            run.status === 'completed'
                              ? 'bg-emerald-500/10 ring-1 ring-emerald-500/20'
                              : run.status === 'failed' || run.status === 'timed_out'
                              ? 'bg-rose-500/10 ring-1 ring-rose-500/20'
                              : isActive
                              ? 'bg-sky-500/10 ring-1 ring-sky-500/20'
                              : 'bg-muted'
                          )}
                        >
                          {run.status === 'completed' && <CheckCircle className="h-4 w-4 text-emerald-500" />}
                          {(run.status === 'failed' || run.status === 'timed_out') && (
                            <XCircle className="h-4 w-4 text-rose-500" />
                          )}
                          {isActive && run.status !== 'queued' && <LoadingSpinner className="h-4 w-4 text-sky-500" />}
                          {run.status === 'queued' && <Clock className="h-4 w-4 text-sky-500" />}
                          {run.status === 'cancelled' && <XCircle className="h-4 w-4 text-muted-foreground" />}
                        </div>
                        <div className="min-w-0">
                          <p className="font-medium text-sm truncate">{run.task.slice(0, 52)}</p>
                          <p className="text-xs text-muted-foreground truncate font-mono">{run.target_url}</p>
                        </div>
                      </div>
                      <div className="flex items-center gap-2 text-right shrink-0 ml-2">
                        <Badge
                          variant={
                            run.status === 'completed'
                              ? 'success'
                              : run.status === 'failed' || run.status === 'timed_out'
                              ? 'destructive'
                              : isActive
                              ? 'info'
                              : 'secondary'
                          }
                        >
                          {run.status.replace(/_/g, ' ')}
                        </Badge>
                        {run.duration_seconds ? (
                          <span className="text-xs text-muted-foreground tabular-nums">
                            {formatDuration(run.duration_seconds)}
                          </span>
                        ) : null}
                      </div>
                    </button>
                  )
                })}
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Asset Summary Strip */}
      <div className="grid gap-4 md:grid-cols-3">
        <Card className="cursor-pointer hover:border-purple-500/40" onClick={() => navigate('/endpoints')}>
          <CardContent className="p-5">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-xs uppercase tracking-wider font-medium text-muted-foreground">Endpoints Discovered</p>
                <p className="text-3xl font-bold mt-1.5 tabular-nums">{stats?.total_endpoints ?? 0}</p>
              </div>
              <div className="p-3 rounded-xl bg-purple-500/10 ring-1 ring-purple-500/20">
                <Globe className="h-5 w-5 text-purple-500" />
              </div>
            </div>
          </CardContent>
        </Card>
        <Card className="cursor-pointer hover:border-indigo-500/40" onClick={() => navigate('/clients')}>
          <CardContent className="p-5">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-xs uppercase tracking-wider font-medium text-muted-foreground">Generated Clients</p>
                <p className="text-3xl font-bold mt-1.5 tabular-nums">{stats?.total_clients ?? 0}</p>
              </div>
              <div className="p-3 rounded-xl bg-indigo-500/10 ring-1 ring-indigo-500/20">
                <Code className="h-5 w-5 text-indigo-500" />
              </div>
            </div>
          </CardContent>
        </Card>
        <Card className="cursor-pointer hover:border-amber-500/40" onClick={() => navigate('/captures')}>
          <CardContent className="p-5">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-xs uppercase tracking-wider font-medium text-muted-foreground">Captures Stored</p>
                <p className="text-3xl font-bold mt-1.5 tabular-nums">{stats?.total_captures ?? 0}</p>
              </div>
              <div className="p-3 rounded-xl bg-amber-500/10 ring-1 ring-amber-500/20">
                <Database className="h-5 w-5 text-amber-500" />
              </div>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
