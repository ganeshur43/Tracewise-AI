import { test, expect } from '@playwright/test'

test('login, inject fault, see incident and acknowledge', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('Username').fill('operator')
  await page.getByLabel('Password').fill('operator-password')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByText('TraceWise AI').first()).toBeVisible()

  await page.getByRole('button', { name: 'Scenario Lab' }).click()
  await page.getByRole('button', { name: 'Start scenario' }).click()
  await expect(page.getByText(/Heuristic suspect|Latest suspected root cause/).first()).toBeVisible({ timeout: 40_000 })

  await page.getByRole('button', { name: 'Incidents' }).click()
  await expect(page.getByText(/Heuristic ranking, not causal proof/)).toBeVisible()
  await page.getByRole('button', { name: 'Acknowledge' }).click()
  await expect(page.getByText(/acknowledged/).first()).toBeVisible({ timeout: 10_000 })
})
