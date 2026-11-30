# Frontend and API v2

## Browser entry points

| Entry | Responsibilities |
| --- | --- |
| [Library](../web/src/main.tsx) | Creates the library and import controllers once. The application subscribes to their snapshots and uses the URL hash for library, project, media and save navigation. |
| [Login](../web/src/login.tsx) | Handles the sign-in form and returns the browser to its destination. |
| [Game controls](../web/src/game-controls.tsx) | Mounts the React toolbar in the Selkies page. Its controller owns VN Stream actions, session status and reconnection. Selkies owns the media surface and desktop input. |

The esbuild script packages these entries, shared code, styles, fonts and icons in `web/dist/`. The container serves the library under `/library/` and the player at `/`. Both reach the same-origin API at `/api/v2/`. Build API URLs through the shared path helper so a player's current page or hash cannot change the destination. [Web build](../web/build.mjs) · [API path helper](../web/src/api/paths.ts) · [Container routes](../containers/root/etc/nginx/vn-stream-locations.conf)

The library HTML revalidates on navigation. The built library and login pages include a version in their script URLs so a browser can load the current entry and its matching chunks after an upgrade.

## Trace the runtime selector

1. The project query asks the engine registry which runtime builds are available. The project response includes `recommendation`, `runtime_options`, a reason for each unavailable option, and project `capabilities`. The Python schema gives the public fields their wire names and types. [Project query](../src/vn_stream/projects/queries.py) · [Project schema](../src/vn_stream/api/schemas/projects.py)
2. The library API client reads the response using the generated `Project` type. The project overview renders the recommendation, disables unavailable builds and translates their reasons. Game details uses the capabilities to decide which tabs to offer. [Library API](../web/src/api/library.ts) · [Runtime selector](../web/src/features/project-details/project-overview.tsx) · [Game details](../web/src/features/project-details/game-details.tsx)
3. On Play, the library controller checks the session. To start a game, it submits the chosen `runtime_id`, or `null` for automatic selection, to `POST /api/v2/projects/{project_id}/start`. The backend checks availability again. After a successful start or resume, the controller navigates the current tab to the stream URL. [Library controller](../web/src/features/library/library-controller.ts) · [Launcher](../src/vn_stream/application/game_launcher.py)

Windows project details include `windows_launch` with the saved entry and current PE candidates. `PUT /api/v2/projects/{project_id}/launch-entry` saves the selected filename. The normal Play request still chooses the runtime. The refresh endpoint includes `discovery.added_project_ids` for the newly discovered games list.

The Game name row in project details opens the name editor. `PUT /api/v2/projects/{project_id}/name` stores a custom name in the portable project manifest and returns the updated project. Send `{"name":null}` to restore the automatically detected name. The response field `name` is the name displayed in details and the library. `custom_name` is null when the project uses its automatically detected or imported name.

To restore a custom name on another server, copy the complete project directory, including `.vn-stream/project.json`, to the matching engine directory and refresh the library.

Windows games with the `windows_save_import` capability have a **Saves** tab for importing an existing Windows save folder. Choose the folder that contains the saves, then select the matching destination and preview the files. When the destination is missing, launch the game and make a save, then stop the game and return to this tab. If a verified title has a bundled all-CG save, it appears as a separate source. Confirming a preview backs up replaced files for download.

The destination list includes existing `save`, `saves` and `savedata` directories at the game root and folders under the game's Wine Documents, AppData and Saved Games directories. Each upload accepts up to 1,024 files and 64 MiB, subject to the server's upload limit. The `/api/v2/projects/{project_id}/windows-saves` endpoints list destinations, receive the resumable folder upload, preview and apply the import, and download the resulting backup.

ONScripter, Kirikiri and Windows projects with `save_view` list recognized saves and available thumbnails through `/api/v2/projects/{project_id}/save-files`. The list shows where each item was found. The `save_file_management` capability enables downloading an original file or a ZIP of its group, uploading one save and its companion or a single-save ZIP, and deleting one group. Stop the game before confirming a write. The preview identifies changed files, and the result links to a backup when the operation replaced or removed files.

Windows save discovery checks supported paths declared in the game's `SaveData/SavePath.txt` before scanning the usual locations. The Saves tab displays recognized slots and system files. An **Imported files** section shows existing files from completed imports that the available format rules did not identify. Both lists refresh after an import.

### When a public field changes

Edit the FastAPI response or request model and its producer. From the repository root, run the generator, verify the result, then typecheck its consumers.

```sh
npm --prefix web run contract:generate
npm --prefix web run contract:check
npm --prefix web run check
```

The generator exports the running application's schema using temporary data and derives TypeScript from it. Commit both generated files with the API change. The JSON client unwraps `data` and optional `pagination` and retains the request ID on API errors. File downloads and Range media use binary responses. The player control WebSocket has a separate message contract. [Generator](../web/generate-contract.mjs) · [OpenAPI](../web/api/openapi-v2.json) · [Generated types](../web/src/api/generated/types.gen.ts) · [JSON client](../web/src/api/client.ts) · [Player protocol](../web/src/api/player.ts)

## State, permissions and presentation

- Put transport and endpoint wrappers in `web/src/api/`. Authenticated calls use the session cookie and include a CSRF token on mutations. Enforce the capability and permission again in the backend route. [Browser authentication](../web/src/api/auth.ts) · [Content routes](../src/vn_stream/api/routes/content.py)
- Keep long-lived uploads and polling with their controllers. Keep save drafts with the editor and run its leave check on navigation. A theme or language change should rerender labels while preserving selection, draft values and active operations. [Library shell](../web/src/app/library-app.tsx) · [Import controller](../web/src/features/imports/import-controller.ts) · [Save editor](../web/src/features/saves/save-editor.tsx)
- For a toolbar change, use the player's supported actions to determine which controls to render and their current availability to enable them. Keep the Selkies video, pointer coordinate mapping and IME input nodes intact. [Player toolbar](../web/src/features/player/player-toolbar.tsx) · [Player viewport](../web/src/features/player/player-viewport.ts)
- Put visible labels in both locale files and derive Ant Design and CSS values from the shared theme. Check keyboard focus, mobile safe areas, narrow layouts and reduced motion when changing controls. [Locales](../src/vn_stream/i18n/locales) · [Theme](../src/vn_stream/ui/theme.json) · [UI provider](../web/src/ui/provider.tsx)

For a selector change, run the [runtime candidate browser tests](../web/tests/runtime-candidates.spec.ts). The web `check` command also enforces the [module dependency rules](../web/check-architecture.mjs).
