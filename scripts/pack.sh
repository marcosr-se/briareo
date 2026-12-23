#!/bin/sh
# Put the app in a zip, and check that what comes out of it is the same app.
#   scripts/pack.sh dist/Briareo.app Briareo.zip
set -eu
app=$1 zip=$2
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT

for program in Briareo briareo-hook; do
  codesign --display --verbose "$app/Contents/MacOS/$program" 2>&1 | grep -q 'flags=.*runtime'
done
for license in Briareo Python python-openssl-3 pywebview; do
  test -s "$app/Contents/Resources/licenses/$license.txt"
done

rm -f "$zip"
ditto -c -k --keepParent "$app" "$zip"  # zip would break its links, and with them its signature
ditto -x -k "$zip" "$out"
codesign --verify --deep --strict "$out/Briareo.app"
diff -r --no-dereference "$app" "$out/Briareo.app"
