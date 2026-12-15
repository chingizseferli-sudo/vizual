import { useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { Ban, Clock, Hourglass } from 'lucide-react'
import { supabase } from '@/lib/supabase'
import { t } from '@/lib/i18n'
import { Button } from '@/components/ui/button'

type AccountStatusScreenProps = {
  status: 'pending' | 'expired' | 'blocked'
  email: string | null
}

// What a customer sees instead of the monitor while their sign-up waits for
// admin approval, after the demo ran out without a paid plan, or while an admin
// has suspended the account.
export function AccountStatusScreen({ status, email }: AccountStatusScreenProps) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const Icon = status === 'pending' ? Clock : status === 'blocked' ? Ban : Hourglass

  const signOut = async () => {
    await supabase.auth.signOut()
    queryClient.clear()
    void navigate({ to: '/sign-in', replace: true })
  }

  return (
    <div className='flex min-h-svh items-center justify-center p-6'>
      <div className='max-w-md space-y-4 rounded-lg border bg-card p-6 text-center shadow-sm'>
        <Icon className='mx-auto size-10 text-muted-foreground' />
        <h1 className='text-lg font-semibold'>
          {status === 'pending'
            ? t('Müraciətiniz qəbul edildi')
            : status === 'blocked'
              ? t('Hesab dayandırılıb')
              : t('Demo müddəti bitdi')}
        </h1>
        <p className='text-sm text-muted-foreground'>
          {status === 'pending'
            ? t(
                'Admin təsdiqindən sonra hesabınız aktiv olacaq və 7 günlük demo başlayacaq.'
              )
            : status === 'blocked'
              ? t('Hesabınız müvəqqəti dayandırılıb. Ətraflı məlumat üçün bizimlə əlaqə saxlayın.')
              : t('Plan seçmək üçün bizimlə əlaqə saxlayın.')}
        </p>
        {email ? <p className='text-xs text-muted-foreground'>{email}</p> : null}
        <Button variant='outline' onClick={() => void signOut()}>
          {t('Çıxış')}
        </Button>
      </div>
    </div>
  )
}
