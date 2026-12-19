import { useEffect, useState } from 'react'
import { Outlet, NavLink, useLocation, useNavigate } from 'react-router-dom'
import { cn } from '../lib/utils'
import {
  LayoutDashboard,
  FolderKanban,
  Search,
  History,
  Globe,
  Database,
  Code,
  Settings,
  HelpCircle,
  Menu,
  ChevronLeft,
  ChevronRight,
  User,
  LogOut,
  Moon,
  Sun,
  Bell,
  Plus,
  Terminal,
} from 'lucide-react'
import toast from 'react-hot-toast'
import { Button } from './ui/Button'
import { useAuthStore } from '../lib/auth'
import { api } from '../lib/api'

const navigation = [
  { name: 'Overview', href: '/', icon: LayoutDashboard },
  { name: 'Projects', href: '/projects', icon: FolderKanban },
  { name: 'API Discovery', href: '/discover', icon: Search, badge: 'New' },
  { name: 'Runs & History', href: '/runs', icon: History },
  { name: 'API Endpoints', href: '/endpoints', icon: Globe },
  { name: 'Generated Clients', href: '/clients', icon: Code },
  { name: 'Captures & HAR', href: '/captures', icon: Database },
  { name: 'Settings', href: '/settings', icon: Settings },
  { name: 'Documentation', href: '/docs', icon: HelpCircle },
]

function resolvePageTitle(pathname: string): string {
  if (pathname === '/') return 'Overview'
  if (pathname.startsWith('/runs/') && pathname.length > 6) return 'Live Run Monitor'
  if (pathname.endsWith('/runs/new') || pathname === '/discover' || pathname === '/projects/new') return 'New Discovery'
  if (pathname.startsWith('/projects/') && pathname.length > 10) return 'Project Details'
  const match = navigation.find((n) => n.href !== '/' && pathname.startsWith(n.href))
  return match?.name || 'Studio'
}

export function Layout() {
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [isDark, setIsDark] = useState(() =>
    typeof document !== 'undefined' ? document.documentElement.classList.contains('dark') : true
  )
  const location = useLocation()
  const navigate = useNavigate()
  const { user, logout: logoutAction } = useAuthStore()

  useEffect(() => {
    document.documentElement.classList.toggle('dark', isDark)
    try {
      localStorage.setItem('rae-theme', isDark ? 'dark' : 'light')
    } catch {
      // ignore storage errors
    }
  }, [isDark])

  const handleLogout = async () => {
    try {
      await api.post('/auth/logout')
    } catch {
      // Ignore errors
    }
    logoutAction()
  }

  const handleHealthNotice = async () => {
    try {
      const res = await api.get('/health/stats')
      const running = res.data?.running_jobs ?? 0
      const total = res.data?.total_runs ?? 0
      toast(`${running} active job(s) • ${total} total run(s)`, { icon: '🔔' })
    } catch {
      toast('All caught up — no unread notifications')
    }
  }

  return (
    <div className="flex h-screen bg-background app-shell-glow overflow-hidden">
      {/* Mobile sidebar overlay */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/60 backdrop-blur-xs lg:hidden"
          onClick={() => setSidebarOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Sidebar */}
      <aside
        className={cn(
          'fixed lg:static z-50 flex h-full flex-col border-r border-border/75 bg-card/85 backdrop-blur-xl transition-all duration-300',
          sidebarCollapsed ? 'w-16' : 'w-64',
          !sidebarOpen ? '-translate-x-full lg:translate-x-0' : 'translate-x-0'
        )}
        aria-label="Main navigation"
      >
        {/* Logo */}
        <div className={cn('flex h-16 items-center justify-between border-b border-border/75 px-3.5', sidebarCollapsed && 'justify-center px-2')}>
          {!sidebarCollapsed && (
            <NavLink to="/" className="flex items-center gap-2.5 min-w-0" aria-label="Reverse API Engineer">
              <div className="h-8 w-8 shrink-0 rounded-lg bg-primary/15 ring-1 ring-primary/35 flex items-center justify-center">
                <Terminal className="h-4 w-4 text-primary" />
              </div>
              <div className="min-w-0">
                <p className="font-semibold text-sm tracking-tight whitespace-nowrap truncate">Reverse API</p>
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground font-medium">Engineer Studio</p>
              </div>
            </NavLink>
          )}
          <Button
            variant="ghost"
            size="icon"
            onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
            aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            className="shrink-0"
          >
            {sidebarCollapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
          </Button>
        </div>

        {/* Navigation */}
        <nav className="flex-1 overflow-y-auto p-3 space-y-1" role="navigation" aria-label="Main">
          {navigation.map((item) => {
            const isDiscovery = location.pathname === '/discover' || location.pathname === '/projects/new'
            let isActive = false

            if (item.href === '/discover' || item.href === '/projects/new') {
              isActive = isDiscovery
            } else if (item.href === '/projects') {
              isActive = (location.pathname === '/projects' || location.pathname.startsWith('/projects/')) && !isDiscovery
            } else if (item.href === '/') {
              isActive = location.pathname === '/'
            } else {
              isActive = location.pathname === item.href || location.pathname.startsWith(`${item.href}/`)
            }

            return (
              <NavLink
                key={item.name}
                to={item.href}
                className={cn(
                  'flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-all duration-150',
                  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                  isActive
                    ? 'bg-primary text-primary-foreground shadow-sm shadow-primary/25'
                    : 'text-muted-foreground hover:bg-accent hover:text-foreground',
                  sidebarCollapsed && 'justify-center px-0'
                )}
                aria-current={isActive ? 'page' : undefined}
                title={sidebarCollapsed ? item.name : undefined}
                onClick={() => {
                  if (window.matchMedia('(max-width: 1023px)').matches) setSidebarOpen(false)
                }}
              >
                <item.icon className="h-4.5 w-4.5 flex-shrink-0" aria-hidden="true" />
                {!sidebarCollapsed && (
                  <>
                    <span className="truncate">{item.name}</span>
                    {item.badge && (
                      <span
                        className={cn(
                          'ml-auto px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide rounded-full',
                          isActive
                            ? 'bg-primary-foreground/20 text-primary-foreground'
                            : 'bg-primary/15 text-primary ring-1 ring-primary/25'
                        )}
                      >
                        {item.badge}
                      </span>
                    )}
                  </>
                )}
              </NavLink>
            )
          })}
        </nav>

        {/* User section */}
        <div className={cn('border-t border-border/75 p-3.5', sidebarCollapsed && 'hidden')}>
          <div className="flex items-center gap-2.5">
            <div className="h-8 w-8 rounded-full bg-primary/15 ring-1 ring-primary/30 flex items-center justify-center shrink-0">
              <User className="h-4 w-4 text-primary" />
            </div>
            <div className="flex-1 min-w-0">
              <p className="text-sm font-medium truncate">{user?.full_name || user?.email}</p>
              <p className="text-xs text-muted-foreground truncate">{user?.email}</p>
            </div>
          </div>
          <div className="flex gap-1.5 mt-3">
            <Button variant="outline" size="sm" className="flex-1" onClick={() => navigate('/settings')}>
              <Settings className="h-3.5 w-3.5 mr-1.5" />
              <span>Profile</span>
            </Button>
            <Button variant="ghost" size="icon" onClick={handleLogout} title="Sign out" aria-label="Sign out">
              <LogOut className="h-4 w-4" />
            </Button>
          </div>
        </div>
      </aside>

      {/* Main content */}
      <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
        {/* Topbar */}
        <header className="h-16 shrink-0 border-b border-border/75 bg-card/65 backdrop-blur-xl sticky top-0 z-30">
          <div className="flex h-full items-center justify-between px-4 lg:px-6">
            <div className="flex items-center gap-3 min-w-0">
              <Button
                variant="ghost"
                size="icon"
                className="lg:hidden"
                onClick={() => setSidebarOpen(true)}
                aria-label="Open menu"
              >
                <Menu className="h-5 w-5" />
              </Button>
              <h1 className="text-base font-semibold tracking-tight truncate hidden sm:block">
                {resolvePageTitle(location.pathname)}
              </h1>
            </div>

            <div className="flex items-center gap-2">
              <Button
                variant="ghost"
                size="icon"
                aria-label={isDark ? 'Switch to light mode' : 'Switch to dark mode'}
                title={isDark ? 'Light mode' : 'Dark mode'}
                onClick={() => setIsDark((prev) => !prev)}
              >
                {isDark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
              </Button>

              <Button
                variant="ghost"
                size="icon"
                aria-label="Notifications"
                title="Activity status"
                onClick={handleHealthNotice}
              >
                <Bell className="h-4 w-4" />
              </Button>

              <NavLink to="/projects/new">
                <Button variant="default" size="sm" className="hidden sm:flex">
                  <Plus className="h-4 w-4 mr-1.5" />
                  New Discovery
                </Button>
              </NavLink>
            </div>
          </div>
        </header>

        {/* Page content */}
        <main className="flex-1 overflow-y-auto p-4 lg:p-6">
          <div className="mx-auto max-w-7xl">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  )
}
