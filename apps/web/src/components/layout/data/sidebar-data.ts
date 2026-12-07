import {
  Calculator,
  CreditCard,
  Inbox,
  Globe,
  LayoutDashboard,
  MessageSquareText,
  Send,
  Settings,
  Share2,
  ShieldCheck,
  Users,
  Tv,
} from 'lucide-react'
import { type SidebarData } from '../types'

export const sidebarData: SidebarData = {
  user: {
    name: 'Superadmin',
    email: 'admin@visualmonitor.az',
    avatar: '/avatars/shadcn.jpg',
  },

  teams: [
    {
      name: 'Visual Monitor',
      logo: ShieldCheck,
      plan: 'Superadmin',
    },
  ],

  navGroups: [
    {
      title: 'Əsas idarəetmə',
      items: [
        {
          title: 'Ana panel',
          url: '/admin',
          icon: LayoutDashboard,
        },
        {
          title: 'İstifadəçilər',
          url: '/admin/users',
          icon: Users,
        },
        {
          title: 'Demo müraciətləri',
          url: '/admin/demo-requests',
          icon: Inbox,
        },
        {
          title: 'Təklif və iradlar',
          url: '/admin/feedback',
          icon: MessageSquareText,
        },
        {
          title: 'Plan və abunəliklər',
          url: '/admin/subscriptions',
          icon: CreditCard,
        },
        {
          title: 'Mənbələr',
          url: '/admin/monitor/sources',
          icon: Globe,
        },
        {
          title: 'Telegram bot',
          url: '/admin/telegram',
          icon: Send,
        },
        {
          title: 'Sosial monitorinq',
          url: '/admin/social',
          icon: Share2,
        },
        {
          title: 'TV monitorinqi',
          url: '/admin/tv',
          icon: Tv,
        },
        {
          title: 'Kalkulyator',
          url: '/admin/calculator',
          icon: Calculator,
        },
        {
          title: 'Tənzimləmələr',
          url: '/admin/settings/public-site',
          icon: Settings,
        },
      ],
    },
  ],
}
