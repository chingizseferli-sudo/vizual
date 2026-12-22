import { usePublicSiteBrand } from '@/hooks/use-public-site-brand'
import {
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
} from '@/components/ui/sidebar'
import { BrandMark } from '@/components/brand-mark'

export function SidebarBrand() {
  const { siteName, logoUrl, iconUrl } = usePublicSiteBrand()
  const name = siteName || 'Visual Monitor'

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <SidebarMenuButton
          size='lg'
          className='cursor-default hover:bg-transparent'
        >
          <div className='flex aspect-square size-8 items-center justify-center rounded-lg bg-sidebar-primary text-sidebar-primary-foreground'>
            <BrandMark
              logoUrl={logoUrl}
              iconUrl={iconUrl}
              siteName={name}
              variant='icon'
              imageClassName='size-6'
            />
          </div>
          <div className='grid flex-1 text-start text-sm leading-tight'>
            <span className='truncate font-semibold'>{name}</span>
            <span className='truncate text-xs'>İdarəetmə paneli</span>
          </div>
        </SidebarMenuButton>
      </SidebarMenuItem>
    </SidebarMenu>
  )
}
