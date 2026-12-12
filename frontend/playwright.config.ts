import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  use: { baseURL: 'http://127.0.0.1:5173', trace: 'retain-on-failure' },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [{ command: 'npm run dev -- --host 127.0.0.1', port: 5173, reuseExistingServer: true },
              { command: 'python -m uvicorn tracewise.api:app --host 127.0.0.1 --port 8000', cwd: '..', port: 8000, reuseExistingServer: true, env: { TRACEWISE_OPERATOR_USERNAME: 'operator', TRACEWISE_OPERATOR_PASSWORD: 'operator-password', TRACEWISE_VIEWER_USERNAME: 'viewer', TRACEWISE_VIEWER_PASSWORD: 'viewer-password' } }]
})
