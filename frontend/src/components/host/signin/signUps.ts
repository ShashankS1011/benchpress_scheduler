// Who may create an account with a provider: Social Login Key `sign_ups` (frappe provider_allows_signup). Empty
// follows Website Settings `disable_signup` (the main switch, "Allow people to create an account"). The radio value
// for empty is 'main', because a radio needs a non-empty value.
import { __ } from '@/i18n'

export type SignUpChoice = 'main' | 'Allow' | 'Deny'

export function signUpChoice(value: string | null | undefined): SignUpChoice {
  return value === 'Allow' || value === 'Deny' ? value : 'main'
}

export function signUpValue(choice: string): '' | 'Allow' | 'Deny' {
  return choice === 'Allow' || choice === 'Deny' ? choice : ''
}

/** `signup` is the main switch, or null when this person cannot read it. */
export function signUpOptions(signup: boolean | null) {
  const main = signup === null ? __('Same as the main switch') : signup ? __('Same as the main switch (now on)') : __('Same as the main switch (now off)')
  return [
    { value: 'main', label: main, testid: 'sign-ups-main' },
    { value: 'Allow', label: __('Yes, even when the main switch is off'), testid: 'sign-ups-allow' },
    { value: 'Deny', label: __('No, only people who already have an account'), testid: 'sign-ups-deny' },
  ]
}

/** The New people cell of a provider row. */
export function signUpWords(value: string | null | undefined, signup: boolean | null): string {
  const choice = signUpChoice(value)
  if (choice === 'Allow') return __('Allowed')
  if (choice === 'Deny') return __('Not allowed')
  return signup === null ? __('Main switch') : signup ? __('Main switch (on)') : __('Main switch (off)')
}
