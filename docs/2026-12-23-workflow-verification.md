# Research Lab desktop verification

## Starting point

Work started from `ee15976` on Windows x64 with Python 3.11.9. The plan
describes an older revision. The branch already includes the portable QA
fixtures, resource matching, Orchestra imports and the RunSummary reader.

`git status --short -uall` initially listed 22 tracked edits or deletions
and 152 untracked paths. The index was clean. The working tree contained
several interdependent changes that are needed to run the tests from Git.

| Group | Initial state | Treatment |
| --- | --- | --- |
| Labs and packaging | Modified entry point, benchmark panel relocation, dev readers, roster, locks, tests, CI and build guide | Review together with their callers and preserve the dev launcher |
| Persistence | Modified Crew, storage and worker plus local finalizer and regression tests | Verify fault injection and include the finalizer in the release roster |
| Existing documentation and assets | Both READMEs, branches, workspace screenshot and 137 untracked documentation paths | Leave unrelated drafts, diagrams and historical receipts in place |
| Local tools | Four untracked skill files | Outside the application |
| Ignored state | Local environments, credentials, profile, experiments, generated output and caches | Exclude from source copies, tests and commits |

The initial working tree passed release preflight. An isolated source copy
passed 2,465 tests and 80 subtests with 19 skips and six Qt deprecation
warnings. Seventeen skips require private historical artifacts and two
require symbolic link privileges. These are separate from clean-checkout and
packaged checks. Two fresh virtual environments were populated offline from
the hash-locked Windows files. Dependency checks passed for 46 test packages
and 35 build packages.

Run all checks on disposable data. Use the commands in
[`python-app/BUILD_WINDOWS.md`](../python-app/BUILD_WINDOWS.md).
Local results do not establish hosted CI, independent review, live provider
quality, release signing, or a trial period.
