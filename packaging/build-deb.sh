#!/bin/sh
set -eu
umask 022

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
output_dir=${1:-"$project_dir"}
build_dir=$(mktemp -d)
stage="$build_dir/package"
trap 'rm -rf -- "$build_dir"' EXIT
trap 'exit 1' HUP INT TERM

version=$(sed -n 's/^Version: \(.*\)-[^-]*$/\1/p' "$project_dir/packaging/control")
app_dir="$stage/usr/lib/rah-download-manager"
doc_dir="$stage/usr/share/doc/rah-download-manager"
icon_src="$project_dir/packaging/icons"
icon_dir="$stage/usr/share/icons/hicolor"

install -d "$app_dir/ui" "$doc_dir" "$stage/usr/bin" "$output_dir"
install -Dm644 "$project_dir/packaging/control" "$stage/DEBIAN/control"
install -Dm755 "$project_dir/packaging/postinst" "$stage/DEBIAN/postinst"
install -Dm755 "$project_dir/packaging/prerm" "$stage/DEBIAN/prerm"
install -Dm755 "$project_dir/packaging/postrm" "$stage/DEBIAN/postrm"
install -Dm644 "$project_dir/packaging/rah-download-manager.desktop" \
    "$stage/usr/share/applications/rah-download-manager.desktop"

# Application icon in every size menus, panels and the task switcher ask for.
for size in 16 22 24 32 48 64 128 256 512; do
    install -Dm644 "$icon_src/rah-download-manager-$size.png" \
        "$icon_dir/${size}x${size}/apps/rah-download-manager.png"
done
install -Dm644 "$icon_src/rah-download-manager.svg" "$icon_dir/scalable/apps/rah-download-manager.svg"
install -Dm644 "$icon_src/rah-download-manager-256.png" "$stage/usr/share/pixmaps/rah-download-manager.png"

install -m755 "$project_dir/rah.py" "$app_dir/rah.py"
install -m644 "$project_dir/desktop.py" "$app_dir/desktop.py"
install -m755 "$project_dir/native_host.py" "$app_dir/native_host.py"
install -m755 "$project_dir/packaging/firefox_policy.py" "$app_dir/firefox_policy.py"
install -m644 "$project_dir"/ui/* "$app_dir/ui"
install -m644 "$project_dir/README.md" "$project_dir/CHANGELOG.md" \
    "$project_dir/packaging/README.Debian" "$project_dir/packaging/FIREFOX-SIGNING.md" "$doc_dir"
install -m644 "$project_dir/LICENSE" "$doc_dir/copyright"
ln -s ../lib/rah-download-manager/rah.py "$stage/usr/bin/rah-download-manager"

# Browser extensions, automatic installation files and the browser helper registration.
python3 "$project_dir/packaging/build_extensions.py" "$project_dir" "$stage" "$output_dir" "$version"
(cd "$stage" && find etc -type f | sed 's|^|/|' | sort > DEBIAN/conffiles)

installed_kb=$(du -sk "$stage/usr" "$stage/etc" | awk '{s+=$1} END {print s}')
sed -i "/^Architecture:/a Installed-Size: $installed_kb" "$stage/DEBIAN/control"

(cd "$stage" && find usr etc -type f -print0 | sort -z | xargs -0 md5sum > DEBIAN/md5sums)
dpkg-deb --root-owner-group --build "$stage" "$output_dir"
