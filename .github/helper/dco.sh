#!/usr/bin/env bash
# Every commit of a pull request is signed off under the Developer Certificate of Origin: see the DCO section of
# CONTRIBUTING.md and .github/workflows/dco.yml.
#
#   dco.sh check <base> <head> <base branch>   fail when a commit in base..head, merges skipped, has no sign-off
#   dco.sh selftest                            run check on a scratch repository
#
# Only git and the shell. Commit messages are only read: nothing from the pull request runs.
set -euo pipefail

# A Signed-off-by trailer whose value is "Name <email>", as `git commit -s` writes it.
SIGNOFF='^[^<>]*[^<>[:space:]][^<>]* <[^<>@[:space:]]+@[^<>[:space:]]+>[[:space:]]*$'

signed_off() {
	git log -1 --format='%(trailers:key=Signed-off-by,valueonly,unfold)' "$1" | grep -Eq "$SIGNOFF"
}

check() {
	local base=$1 head=$2 branch=$3 total=0 bad=0 list='' shas sha token fix
	# A separate assignment, so a commit git cannot find fails the check instead of passing with no commits.
	shas=$(git rev-list --no-merges --reverse "$head" "^$base") || {
		echo "::error title=DCO::git cannot list the commits between $base and $head"
		return 2
	}
	for sha in $shas; do
		total=$((total + 1))
		if ! signed_off "$sha"; then
			bad=$((bad + 1))
			# A subject is the contributor's text: drop control characters, so a carriage return cannot start a new
			# line in the log or close the code block in the summary.
			list+="  $(git log -1 --format='%h %s' "$sha" | LC_ALL=C tr -d '\000-\037\177')"$'\n'
		fi
	done

	if [ "$bad" -eq 0 ]; then
		echo "Signed off: $total of $total commits."
		return 0
	fi

	fix=$(printf '%s\n' \
		"Sign off every commit, then update the pull request:" \
		"  git rebase --signoff $branch" \
		"  git push --force-with-lease" \
		"See the DCO section of CONTRIBUTING.md.")
	echo "::error title=DCO::No Signed-off-by line: $bad of $total commits"
	# The runner reads "::command::" and "##[command]" in any log line; stop it while the subjects are printed.
	token=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
	echo "::stop-commands::$token"
	printf 'No Signed-off-by line:\n%s' "$list"
	echo "::$token::"
	printf '\n%s\n' "$fix"
	if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
		# shellcheck disable=SC2016  # the backticks are a markdown fence
		printf '### No Signed-off-by line: %s of %s commits\n\n```text\n%s```\n\n```text\n%s\n```\n' \
			"$bad" "$total" "$list" "$fix" >>"$GITHUB_STEP_SUMMARY"
	fi
	return 1
}

selftest() {
	local repo rc
	repo=$(mktemp -d)
	# Not `( ... ) || rc=$?`: bash ignores set -e inside a subshell on the left of ||, so a failing setup command or
	# case would pass. With set +e outside, set -e works inside: a failing setup command ends the self-test, and a case
	# that fails is counted by fail() and the self-test goes on to the next one.
	set +e
	(
		set -e
		fails=0
		# A clean git: no user config, hooks or commit signing get in the way.
		export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GITHUB_STEP_SUMMARY=''
		export GIT_AUTHOR_NAME='Ada Lovelace' GIT_AUTHOR_EMAIL='ada@example.com'
		export GIT_COMMITTER_NAME='Ada Lovelace' GIT_COMMITTER_EMAIL='ada@example.com'
		cd "$repo"
		git init -q -b develop
		commit() { git commit -q --allow-empty "$@"; }
		fail() { echo "FAIL $*"; fails=$((fails + 1)); }
		commit -m 'base'

		expect() {  # expect pass|fail <name> <head> [text the output must hold]... [!text it must not hold]...
			local want=$1 name=$2 head=$3 out got=pass needle
			shift 3
			out=$(check develop "$head" develop 2>&1) || got=fail
			if [ "$got" != "$want" ]; then
				fail "$name: expected $want, got $got"$'\n'"$out"
				return 0
			fi
			for needle in "$@"; do
				case $needle in
				!*) if grep -qF -- "${needle#!}" <<<"$out"; then fail "$name: has '${needle#!}'"; return 0; fi ;;
				*) if ! grep -qF -- "$needle" <<<"$out"; then fail "$name: lacks '$needle'"; return 0; fi ;;
				esac
			done
			echo "ok   $name"
		}

		git switch -q -c signed develop
		commit -s -m 'Signed commit'
		commit -m 'Two sign-offs' -m 'Signed-off-by: Ada Lovelace <ada@example.com>
Co-Authored-By: Claude <noreply@anthropic.com>
Signed-off-by: Bob <bob@example.com>'
		git switch -q -c side develop
		commit -s -m 'Side commit'
		git switch -q signed
		git merge -q --no-ff --no-edit side  # a merge commit, not signed off: skipped
		expect pass 'signed commits and an unsigned merge pass' signed 'Signed off: 3 of 3 commits.'

		git switch -q -c mixed signed
		commit -m 'Forgot the sign-off'
		commit -s -m 'Signed again'
		expect fail 'one unsigned commit fails' mixed 'No Signed-off-by line: 1 of 5 commits' 'Forgot the sign-off' \
			'!Signed again' 'git rebase --signoff develop' 'git push --force-with-lease'

		git switch -q -c malformed develop
		commit -m 'No email' -m 'Signed-off-by: Ada Lovelace'
		commit -m 'Not a trailer' -m 'Signed-off-by: Ada Lovelace <ada@example.com>' -m 'More text after it.'
		commit -m 'Empty name' -m 'Signed-off-by: <ada@example.com>'
		commit -m 'lowercase key' -m 'signed-off-by: Ada Lovelace <ada@example.com>'
		expect fail 'malformed sign-offs fail' malformed '3 of 4 commits' 'No email' 'Not a trailer' 'Empty name' \
			'!lowercase key'

		git switch -q -c spoof develop
		commit -m '::notice title=DCO::all signed off'
		commit -m "$(printf 'cr\r::warning::carriage return\r```')"
		commit -m '##[add-mask]hide this'
		out=$(check develop spoof develop 2>&1 || true)
		token=$(sed -n 's/^::stop-commands::\(.*\)$/\1/p' <<<"$out")
		if [ ${#token} -lt 32 ]; then
			fail 'subjects are not printed between ::stop-commands:: and a random token'
		elif grep -q $'\r' <<<"$out"; then
			fail 'a carriage return reaches the output'
		elif sed "/^::stop-commands::/,/^::$token::\$/d" <<<"$out" | grep -E '^[[:space:]]*::|##\[' |
			grep -vq '^::error title=DCO::'; then
			fail 'a subject is printed where the runner reads commands'
		else
			echo 'ok   subjects are never read as workflow commands'
		fi

		git switch -q -c empty develop
		expect pass 'no commits pass' empty 'Signed off: 0 of 0 commits.'
		expect fail 'a commit git cannot find fails' 0123456789abcdef0123456789abcdef01234567 'cannot list'

		out=$(check develop mixed main 2>&1 || true)
		if grep -qF 'git rebase --signoff main' <<<"$out"; then
			echo 'ok   the fix names the base branch'
		else
			fail 'the fix does not name the base branch'
		fi
		[ "$fails" -eq 0 ]
	)
	rc=$?
	set -e
	rm -rf "$repo"
	if [ "$rc" -ne 0 ]; then
		echo 'DCO self-test failed.'
		return 1
	fi
	echo 'DCO self-test passed.'
}

case ${1:-} in
check) shift; check "$@" ;;
selftest) selftest ;;
*) echo "usage: $0 check <base> <head> <base branch> | selftest" >&2; exit 2 ;;
esac
