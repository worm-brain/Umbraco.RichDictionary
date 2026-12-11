# ADR 0016: Add an Umbraco 19 package line on .NET 11, sharing the 18 code where 19 agrees

- Status: Accepted
- Date: 2026-12-11
- Amends: ADR 0014
- Issue: planning#97 (standard: planning#94, client auth spike: planning#93, reference
  implementation: Umbraco.LogExplorer ADR 0031)

## Context

Umbraco 19 was released on 2026-12-10. It targets `net11.0` and is a short-term-support (STS)
release, supported to December 2027; 17 is the LTS, supported to November 2028, and stays on
`net10.0` with 18. The package standard (planning, v1.1) gives every package a 19 line built from
the same source tree, so ADR 0014's scheme needs a third major.

What a 19 build of this repository showed:

1. **The package compiles against 19.0.0 unchanged** apart from `RichDictionaryApiDocument.V18.cs`
   and its test, which were guarded `#if UMBRACO_18` alone, so a 19 build had no body for the
   partial `Register` (CS8795). 19 registers the API document exactly as 18 does
   (`AddBackOfficeOpenApiDocument`). The members the package and its tests use, such as
   `IDataTypeService.GetAsync(string)` and the `UmbracoHelper` constructor, still exist.
2. **Markdig:** Umbraco 19.0.0 requires Markdig 1.5.1 or later, so that is the 19 floor
   (`MarkdigFloor`); a lower one is a NuGet downgrade (NU1605).
3. **Security pins:** the 10.0.x pins of `System.Security.Cryptography.Pkcs`/`.Xml`,
   `Microsoft.Extensions.Identity.Core` and `MessagePack` would be NuGet downgrades on 19 (NU1605,
   an error under `-warnaserror`), because 19 resolves the 11.0.x versions. The one advisory a 19
   restore flags is GHSA-jhxf-6qff-p2jg in `Microsoft.Bcl.Cryptography` 10.0.2, fixed in 11.0.1.
4. **Client auth:** 19 authenticates the backoffice with a session cookie and deprecates
   `getOpenApiConfiguration().token` (it returns `undefined` and logs a deprecation on every
   call), while 17 and 18 still need the placeholder `Authorization` header (planning#93). The
   client's deep imports (the Tiptap manifests in the component tests and `constants.test.ts`) and
   the Monaco and Markdown aliases of the component-test config all still resolve against
   `@umbraco-cms/backoffice` 19.0.0, and the typecheck, unit tests and component tests pass there.
5. **Samples:** Umbraco 19's project template has no `Views` folder, defaults ModelsBuilder to
   `Nothing`, and no longer reads `AllowEditInvariantFromNonDefault`, `SanitizeTinyMce` or
   `MacroErrors`. 19 resolves ImageSharp 4, which has the fixes the 17/18 sites suppress, and
   strips `Cache=Shared` from a SQLite connection string at every start.
6. **Packing on net11.0:** the static web assets SDK now packs a generated
   `buildTransitive/<PackageId>.targets` (a chain to the package's static web assets) where it
   used to pack only `.props`. It collides with the package's own `buildTransitive` targets file,
   which registers the appsettings schema (NU5118, an error under `-warnaserror`).

## Decision

- **A third line.** `-p:UmbracoMajor=19` builds `19.x.y` against `[19.0.0, 20.0.0)`, with tests and
  samples on 19.0.0 and a Markdig floor of 1.5.1. `Directory.Build.props` switches the target
  framework to `net11.0` for 19 and keeps `net10.0` for 17 and 18. `global.json` pins SDK 11.0.101
  for every major; CI installs the .NET 10 SDK alongside it for the 17/18 runtime and CSharpier.
- **Paired files, widened guards (amends ADR 0014).** A `*.V<n>.cs` file is named after the
  earliest major it serves, and its guard lists every major it serves. Code that 18 and 19 share
  stays in the `*.V18.cs` file under `#if UMBRACO_18 || UMBRACO_19` (`RichDictionaryApiDocument`
  and its test); a `*.V19.cs` file exists only where 19 differs. Where 19 differs and 17 and 18
  agree, the pair is `*.V17.cs` (`#if UMBRACO_17 || UMBRACO_18`) and `*.V19.cs` (`#if UMBRACO_19`).
  Every major compiles exactly one body of each partial member, and there is still no inline `#if`
  in shared files.
- **Security pins per major.** The 10.0.x pins and their references carry
  `'$(UmbracoMajor)' == '17' or '$(UmbracoMajor)' == '18'`. `Microsoft.Bcl.Cryptography` is pinned
  on every major at a version per major (10.0.16 for 17/18, 11.0.1 for 19), so its references are
  unconditional. The shipped package references none of them. A skipped sample site (the other
  majors' sites in a solution build) restores with its NuGet audit off, because that graph is
  never built or run; each site is audited on its own major.
- **One client bundle.** The entry point hands the generated client to the auth context's
  `configureClient` when it exists (17.3+, every 18 and 19), which sets the right auth for the
  running major and binds core's default response interceptors, and falls back to
  `getOpenApiConfiguration()` on 17.0-17.2 (`configureApiClient`). The check is structural, so the
  client still typechecks against the 17.0.0 floor.
- **Own buildTransitive targets on net11.0.** The 19 build sets
  `StaticWebAssetsDisableProjectBuildTransitivePropsFileGeneration`, the SDK's documented switch for
  packages with their own targets, and the package's targets file imports the static web assets
  chain (`buildMultiTargeting/<PackageId>.targets`) when the package has it. The smoke test proves
  both the schema and the client bundle on an installed 19 package.
- **Site19** at https://localhost:44460 (e2e 44464) follows the 19 template: no generated models,
  none of the dropped settings, no `Cache=Shared` and no ImageSharp audit suppressions. Unlike the
  template, and unlike LogExplorer's Site19, it keeps `Views/testPage.cshtml`, because rendering
  dictionary values with the HTML helpers is half of what this package does. The view uses no
  generated models, so `_ViewImports.cshtml` drops the `PublishedModels` using, and the site
  compiles its views at build time instead of setting `RazorCompileOnBuild` to false.
- **CI, e2e, security and release** run 17, 18 and 19; a `v19.*` tag releases the 19 line, and the
  smoke test accepts `--major 19` (harness v0.2.0 signs in to 19 by cookie). The e2e suite's own
  Management API calls keep the placeholder bearer header, which 19 accepts next to the cookie.

## Consequences

- Three packages to release per version, and roughly a third more CI time.
- 19 is STS: its line is supported until Umbraco ends 19's support (December 2027), then dropped by
  a decision recorded in a new ADR first.
- Behind `configureClient`, core's interceptors also apply to the package's client on 17.3+, 18
  and 19: a failed configuration request now also raises the backoffice's own error notification,
  as well as falling back to the plain textarea, and an expired session is retried after the
  backoffice signs in again.
- `dotnet add package` without `--version` now picks the 19 line, so the install instructions name
  the line for each major.
- A future difference between 18 and 19 moves that code out of the `*.V18.cs` file into a new
  `*.V19.cs` file and narrows the `*.V18.cs` guard back to `#if UMBRACO_18`.
