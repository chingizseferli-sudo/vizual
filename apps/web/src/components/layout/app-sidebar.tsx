import { useLayout } from '@/context/layout-provider'
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarHeader,
  SidebarRail,
} from '@/components/ui/sidebar'
import { sidebarData } from './data/sidebar-data'
import { NavGroup } from './nav-group'
import { NavUser } from './nav-user'
import { SidebarBrand } from './sidebar-brand'

type SidebarUser = {
  name: string
  email: string
}

type AppSidebarProps = {
  user?: SidebarUser
}

const fallbackUser: SidebarUser = {
  name: 'Visual Monitor',
  email: '—',
}

export function AppSidebar({ user }: AppSidebarProps) {
  const { collapsible, variant } = useLayout()

  return (
    <Sidebar collapsible={collapsible} variant={variant}>
      <SidebarHeader>
        <SidebarBrand />
      </SidebarHeader>
      <SidebarContent>
        {sidebarData.navGroups.map((props) => (
          <NavGroup key={props.title} {...props} />
        ))}
      </SidebarContent>
      <SidebarFooter>
        <NavUser user={user ?? fallbackUser} />
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  )
}
