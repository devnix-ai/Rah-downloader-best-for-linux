# Signing the Rah add-on for Firefox

Firefox only installs add-ons that Mozilla has signed. Signing is free, automatic and private
("unlisted": the add-on is not published on the add-ons site). You do it once per Rah version.

## 1. Create a free developer account

Open https://addons.mozilla.org/developers/ and sign in or create a Firefox account.

## 2. Have Mozilla sign the add-on (no tools needed)

1. Build the package once: `sh packaging/build-deb.sh`. This writes `rah-firefox-<version>.zip` next to the `.deb`.
2. Open https://addons.mozilla.org/developers/addon/submit/distribution and choose **On your own**.
3. Upload `rah-firefox-<version>.zip`. Mozilla checks it automatically, usually within a few minutes.
4. Download the signed `.xpi` from the add-on's page in the Developer Hub.

## 2 (alternative). Sign from the terminal

Create API credentials at https://addons.mozilla.org/developers/addon/api/key/, then:

```bash
sudo apt install npm
cd rah-firefox-build && unzip ../rah-firefox-<version>.zip
npx web-ext sign --channel=unlisted --api-key="$AMO_JWT_ISSUER" --api-secret="$AMO_JWT_SECRET"
```

The signed file appears in `web-ext-artifacts/`.

## 3. Put it in the project and rebuild

Save the signed file as `packaging/firefox/rah-firefox-signed.xpi` and run `sh packaging/build-deb.sh`
again. When the package is installed, Firefox installs the add-on on its next start (through
`/etc/firefox/policies/policies.json`). Firefox shows "Your browser is being managed by your
organization" in its settings because of this policy; that is expected.

## Until it is signed

Load the unsigned copy for the current session: open `about:debugging#/runtime/this-firefox`,
choose **Load Temporary Add-on…** and pick
`/usr/share/rah-download-manager/firefox/rah-unsigned.xpi`. Firefox removes it when it closes.
