#!/bin/sh
set -eu
umask 022

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
output_dir=${1:-"$project_dir"}
build_dir=$(mktemp -d)
stage="$build_dir/package"
trap 'rm -rf -- "$build_dir"' EXIT
trap 'exit 1' HUP INT TERM

app_dir="$stage/usr/lib/rah-download-manager"
doc_dir="$stage/usr/share/doc/rah-download-manager"
extension_dir="$stage/usr/share/rah-download-manager/extension"

install -d "$app_dir/ui" "$doc_dir" "$extension_dir" "$stage/usr/bin" "$output_dir"
install -Dm644 "$project_dir/packaging/control" "$stage/DEBIAN/control"
install -Dm644 "$project_dir/packaging/rah-download-manager.desktop" \
    "$stage/usr/share/applications/rah-download-manager.desktop"
install -m755 "$project_dir/rah.py" "$app_dir/rah.py"
install -m644 "$project_dir/desktop.py" "$app_dir/desktop.py"
install -m644 "$project_dir"/ui/* "$app_dir/ui"
install -m644 "$project_dir"/extension/* "$extension_dir"
install -m644 "$project_dir/README.md" "$project_dir/CHANGELOG.md" \
    "$project_dir/packaging/README.Debian" "$doc_dir"
install -m644 "$project_dir/LICENSE" "$doc_dir/copyright"
ln -s ../lib/rah-download-manager/rah.py "$stage/usr/bin/rah-download-manager"

(cd "$stage" && find usr -type f -print0 | sort -z | xargs -0 md5sum > DEBIAN/md5sums)
dpkg-deb --root-owner-group --build "$stage" "$output_dir"
