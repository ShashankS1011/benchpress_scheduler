// What a visitor sees on the sign-in page, in words (design.md §5.2), so staff need not open the page to check. Each
// part is a whole sentence for the translator; the ways are joined with Intl.ListFormat in the page's language.
import { __ } from '@/i18n'
import { isShown, joinWords, providerLabel, type WaysState } from './guard'

export function shownWays(state: WaysState): string[] {
  const words: string[] = []
  if (state.password) words.push(__('email and password'))
  if (state.ldap) words.push(__('LDAP sign-in'))
  const providers = state.keys
    .filter(isShown)
    .map(providerLabel)
    .sort((first, second) => first.localeCompare(second, undefined, { sensitivity: 'base' }))
  for (const label of providers) words.push(__('Continue with {0}', [label]))
  if (state.emailLink) words.push(__('a sign-in link by email'))
  return words
}

/** `signup` is null when this person cannot read the main switch: the sentence then says nothing about new people. */
export function signInSentence(state: WaysState, signup: boolean | null): string {
  const ways = shownWays(state)
  const first = ways.length ? __('The sign-in page shows {0}.', [joinWords(ways)]) : __('The sign-in page shows no way in.')
  if (signup === null) return first
  const second = signup ? __('New people can create an account.') : __('New people cannot create an account: they join by invite.')
  return first + ' ' + second
}
