# /// script
# requires-python = ">=3.9"
# dependencies = ["umbraco-spawn-harness @ git+https://github.com/worm-brain/umbraco-spawn-harness@v0.2.0"]
# ///
"""Pre-publish smoke test of the packed Rich Dictionary nupkg.

The sample sites reference the package *project*, so they never see what `dotnet pack` produces. This
script does: for each Umbraco version of one major it spawns a clean site with umbraco-spawn-harness,
installs Umbraco.Community.RichDictionary from a local folder of packed .nupkg files, builds and starts it
(the first start runs the unattended install), signs in as the admin and checks that the package works as
installed from NuGet, first in the default `Rte` mode (no RichDictionary configuration at all) and then in
`Markdown` mode:

- the site runs the Umbraco version it was spawned with (the package's range must not pull in a newer one)
- the build copied the package's appsettings schema into the site and referenced it
- /manifest/manifest lists the static manifest, stamped with the package version, and the `umbracoCli`
  declaration with the mode's `dictionaryValueFormat`
- the client bundle the manifest names, and the chunks it imports, are served from App_Plugins
- GET /umbraco/umbracorichdictionary/api/v1/configuration reports the mode

The site is removed afterwards, also on failure (unless --keep).

    dotnet pack src/Umbraco.Community.RichDictionary -o <pkgs> -p:UmbracoMajor=17 -p:Version=17.0.0-alpha.0
    uv run tests/package-smoke/smoke_nupkg.py --packages <pkgs> --major 17

By default the versions tried are the floor of the package's declared Umbraco range (from
Directory.Packages.props) and the newest stable release of the major; --umbraco overrides that.
Exits 1 when any version fails.
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from umbraco_spawn_harness import (SpawnError, heading, nuget_global_packages, remove_tree, resolve_umbraco_version,
                                   say, scaffold, utf8_stdio, warn)

PACKAGE_ID = "Umbraco.Community.RichDictionary"
# The API route keeps its original name; see CLAUDE.md.
CONFIGURATION_PATH = "/umbraco/umbracorichdictionary/api/v1/configuration"
SCHEMA_FILE = "appsettings-schema.Umbraco.Community.RichDictionary.json"
CLI_EXTENSION_TYPE = "umbracoCli"
# EditorMode -> the `dictionaryValueFormat` the CLI declaration advertises (CliManifestReader).
MODES = {"Rte": "html", "Markdown": "markdown"}
# Environment variables override appsettings.json in ASP.NET Core, and the site inherits this process's.
MODE_ENV = "RichDictionary__EditorMode"
REPO_ROOT = Path(__file__).resolve().parents[2]


class SmokeFailure(Exception):
    """A check against the running site failed."""


# --------------------------------------------------------------- inputs --
def read_packages(folder):
    """Read the id and version of every .nupkg in a folder from its .nuspec.

    :param folder: the folder `dotnet pack -o` wrote to.
    :returns: a dict of package id to version.
    :raises SystemExit: when the folder holds no Rich Dictionary package.
    """
    packages = {}
    for nupkg in sorted(Path(folder).glob("*.nupkg")):
        with zipfile.ZipFile(nupkg) as archive:
            nuspec = next(n for n in archive.namelist() if n.endswith(".nuspec") and "/" not in n)
            root = ElementTree.fromstring(archive.read(nuspec))
        # The nuspec namespace varies with the NuGet version, so match on local names.
        meta = next(el for el in root if el.tag.endswith("metadata"))
        fields = {el.tag.split("}")[-1]: el.text for el in meta}
        packages[fields["id"]] = fields["version"]
    if PACKAGE_ID not in packages:
        sys.exit(f"error: no {PACKAGE_ID} .nupkg in {folder}")
    return packages


def declared_floor(major):
    """The lowest Umbraco version the package declares for a major (UmbracoPackageRange).

    :param major: 17, 18 or 19.
    :returns: the floor version, e.g. `17.0.0`.
    :raises SystemExit: when Directory.Packages.props has no range for the major.
    """
    props = (REPO_ROOT / "Directory.Packages.props").read_text(encoding="utf-8")
    match = re.search(rf"'\$\(UmbracoMajor\)' == '{major}'\">\s*<UmbracoPackageRange>\[\s*([^,\]\s]+)", props)
    if not match:
        sys.exit(f"error: no UmbracoPackageRange for Umbraco {major} in Directory.Packages.props")
    return match.group(1)


def versions_to_try(major):
    """The declared floor of the major and its newest stable release, without duplicates.

    :param major: 17, 18 or 19.
    :returns: the exact Umbraco versions.
    """
    latest = resolve_umbraco_version(str(major)) or sys.exit(f"error: no stable Umbraco {major} on nuget.org")
    return list(dict.fromkeys([declared_floor(major), latest]))


# ----------------------------------------------------------------- site --
def evict_from_cache(packages):
    """Delete the packages' exact versions from the NuGet global-packages folder.

    A local rebuild keeps the same version (`17.0.0-alpha.0`), and restore would otherwise reuse the
    first copy it extracted rather than the freshly packed one.

    :param packages: a dict of package id to version.
    """
    cache = nuget_global_packages()
    for package, version in packages.items():
        remove_tree(cache / package.lower() / version.lower())


def write_nuget_config(site, folder):
    """Give the site a nuget.config with the local package folder next to nuget.org.

    The harness's `add_package(source=...)` only applies to the `dotnet add package` step, not to the
    restore `build` runs, so the source has to live in configuration. Source mapping sends the Rich
    Dictionary package to the local folder only, so nothing of the same id and version on nuget.org
    can stand in for what was just packed.

    :param site: the scaffolded harness `Site`.
    :param folder: the folder of .nupkg files.
    """
    (site.dir / "nuget.config").write_text(f"""<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <packageSources>
    <clear />
    <add key="nuget.org" value="https://api.nuget.org/v3/index.json" />
    <add key="rich-dictionary-local" value="{Path(folder).resolve()}" />
  </packageSources>
  <packageSourceMapping>
    <packageSource key="rich-dictionary-local">
      <package pattern="{PACKAGE_ID}" />
    </packageSource>
    <packageSource key="nuget.org">
      <package pattern="*" />
    </packageSource>
  </packageSourceMapping>
</configuration>
""", encoding="utf-8")


# --------------------------------------------------------------- checks --
def call(session, url):
    """Send an authenticated GET to the site (any path, not only the Management API).

    :param session: the harness `ManagementApi` from `admin_session()`.
    :param url: the path from the site root, e.g. `/umbraco/management/api/v1/manifest/manifest`.
    :returns: the parsed JSON body.
    :raises SmokeFailure: when the status is not 200 or the body is not JSON.
    """
    # From Umbraco 19 the harness signs in with a cookie session (token None): the cookies alone
    # authenticate, and no Authorization header is sent. Before 19 the bearer token does.
    headers = {"Authorization": f"Bearer {session.token}"} if session.token is not None else {}
    status, _, text = session.http.request("GET", session.host + url, headers=headers)
    if status != 200:
        raise SmokeFailure(f"GET {url} returned HTTP {status}: {text[:300]}")
    try:
        return json.loads(text)
    except ValueError:
        raise SmokeFailure(f"GET {url} did not return JSON: {text[:300]}") from None


def check(condition, message):
    """Raise a SmokeFailure with the message when the condition is false."""
    if not condition:
        raise SmokeFailure(message)


def check_schema(site):
    """Check the build copied the appsettings schema into the site (the buildTransitive targets ran).

    :param site: the built harness `Site`.
    :raises SmokeFailure: when the schema file or its reference is missing.
    """
    check((site.project / SCHEMA_FILE).is_file(), f"{SCHEMA_FILE} was not copied into the site")
    combined = site.project / "appsettings-schema.json"
    check(combined.is_file() and SCHEMA_FILE in combined.read_text(encoding="utf-8"),
          f"appsettings-schema.json does not reference {SCHEMA_FILE}")
    say("The appsettings schema is copied and referenced")


def run_checks(site, package_version, mode):
    """Run every check against a site started in one editor mode.

    :param site: the running harness `Site`.
    :param package_version: the version of the package under test.
    :param mode: the editor mode the site was started with (`Rte` or `Markdown`).
    :raises SmokeFailure: on the first failing check.
    :raises SpawnError: when the admin cannot sign in.
    """
    session = site.admin_session()

    # The version that actually runs, so a floor test cannot silently resolve a newer Umbraco.
    running = call(session, "/umbraco/management/api/v1/server/information").get("version", "")
    check(running.split("+")[0] == site.umbraco_version,
          f"The site runs Umbraco {running}, expected {site.umbraco_version}")

    # Both of the package's manifests: the static one from App_Plugins (proves the static web assets
    # shipped, with the version stamped in) and the CLI declaration CliManifestReader adds.
    manifests = [m for m in call(session, "/umbraco/management/api/v1/manifest/manifest")
                 if m.get("id") == PACKAGE_ID]
    static = next((m for m in manifests if m.get("name")), None)
    check(static, "The static umbraco-package.json manifest is missing from /manifest/manifest")
    check(static.get("version") == package_version,
          f"The static manifest has version {static.get('version')!r}, expected {package_version!r}")
    cli = next((e for m in manifests for e in m.get("extensions", []) if e.get("type") == CLI_EXTENSION_TYPE),
               None)
    check(cli, f"No {CLI_EXTENSION_TYPE} extension in /manifest/manifest")
    value_format = (cli.get("meta") or {}).get("dictionaryValueFormat")
    check(value_format == MODES[mode], f"dictionaryValueFormat is {value_format!r}, expected {MODES[mode]!r}")

    # The client entry point the static manifest names is served, and so is every chunk it imports.
    bundle = next((e.get("js") for e in static.get("extensions", []) if e.get("type") == "bundle"), None)
    check(bundle, "The static manifest has no bundle extension")
    status, _, text = session.http.request("GET", session.host + bundle)
    check(status == 200 and text.strip(), f"GET {bundle} returned HTTP {status}")
    for chunk in sorted(set(re.findall(r"\./([\w.-]+\.js)", text))):
        url = f"{bundle.rsplit('/', 1)[0]}/{chunk}"
        status, _, _ = session.http.request("GET", session.host + url)
        check(status == 200, f"GET {url} (imported by the bundle) returned HTTP {status}")

    # The package's own Management API endpoint, which reads the bound options.
    editor_mode = call(session, CONFIGURATION_PATH).get("editorMode")
    check(editor_mode == mode, f"The configuration endpoint reports editorMode {editor_mode!r}, expected {mode!r}")

    say(f"{mode}: Umbraco {running}, both manifests ({package_version}), the bundle and the configuration "
        "endpoint OK")


def smoke(root, umbraco, folder, packages, keep):
    """Spawn one Umbraco version, install the package, run the checks in each mode and remove the site.

    :param root: the sites folder.
    :param umbraco: the exact Umbraco version.
    :param folder: the folder of .nupkg files.
    :param packages: a dict of package id to version.
    :param keep: leave the site (stopped) instead of removing it.
    :returns: None when every check passed, else the failure message.
    """
    site = None
    try:
        site = scaffold(root, f"richdictionary-{umbraco}-{time.strftime('%H%M%S')}", umbraco)
        write_nuget_config(site, folder)
        site.add_package(PACKAGE_ID, packages[PACKAGE_ID])
        print("Building", flush=True)
        site.build()
        check_schema(site)
        for mode in MODES:
            # Rte runs with no RichDictionary configuration at all, which is also the zero-configuration check.
            if mode == "Rte":
                os.environ.pop(MODE_ENV, None)
            else:
                os.environ[MODE_ENV] = mode
            site.start()
            run_checks(site, packages[PACKAGE_ID], mode)
            site.stop()
        return None
    except (SpawnError, SmokeFailure) as e:
        if site:
            print(site.tail_log(), file=sys.stderr)
        return str(e)
    finally:
        os.environ.pop(MODE_ENV, None)
        if site:
            site.stop()
            if not keep:
                site.remove()


def main():
    utf8_stdio()
    p = argparse.ArgumentParser(prog="smoke_nupkg.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--packages", required=True, help="Folder of packed .nupkg files (dotnet pack -o)")
    p.add_argument("--major", required=True, type=int, choices=(17, 18, 19), help="Umbraco major the package targets")
    p.add_argument("--umbraco", action="append", help="Exact Umbraco version to try (repeatable; default: floor and latest)")
    p.add_argument("--root", help="Folder for the spawned sites (default: a new temp folder)")
    p.add_argument("--keep", action="store_true", help="Leave the sites (stopped) instead of removing them")
    a = p.parse_args()

    packages = read_packages(a.packages)
    version = packages[PACKAGE_ID]
    if version.split(".")[0] != str(a.major):
        sys.exit(f"error: {PACKAGE_ID} {version} is not an Umbraco {a.major} build")
    for umbraco in a.umbraco or []:
        if umbraco.split(".")[0] != str(a.major):
            sys.exit(f"error: Umbraco {umbraco} is not Umbraco {a.major}")
    umbraco_versions = a.umbraco or versions_to_try(a.major)
    root = Path(a.root) if a.root else Path(tempfile.mkdtemp(prefix="richdictionary-smoke-"))
    evict_from_cache(packages)

    results = {}
    for umbraco in umbraco_versions:
        heading(f"{PACKAGE_ID} {version} on Umbraco {umbraco}")
        results[umbraco] = smoke(root, umbraco, a.packages, packages, a.keep)
        if results[umbraco]:
            warn(f"Umbraco {umbraco}: {results[umbraco]}")

    print()
    for umbraco, failure in results.items():
        print(f"  Umbraco {umbraco}: {'FAIL - ' + failure.splitlines()[0] if failure else 'pass'}")
    failed = [u for u, f in results.items() if f]
    print(f"{len(results) - len(failed)}/{len(results)} passed" + (f" (sites kept in {root})" if a.keep else ""))
    if not a.keep and not a.root:
        shutil.rmtree(root, ignore_errors=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
