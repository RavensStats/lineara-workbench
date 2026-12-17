// A visitor without an account: the landing page, the footer's links and an unknown URL.
import { expect, test } from '../helpers/test.js'

test('the landing page explains the site and the footer leads to privacy and guidelines', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveTitle('Linear A Workbench')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Linear A Workbench')
  await expect(page.getByRole('link', { name: 'Browse tablets' })).toBeVisible()
  await expect(page.getByTestId('home-request-invite')).toBeVisible()

  const footer = page.getByTestId('site-footer')
  await expect(footer.getByTestId('footer-source')).toHaveAttribute('href', /^https:\/\/github\.com\//)
  await expect(footer).toContainText('CC BY-NC-SA 4.0')

  await footer.getByRole('link', { name: 'Privacy' }).click()
  await expect(page).toHaveURL(/\/privacy$/)
  await expect(page).toHaveTitle('Privacy · Linear A Workbench')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Privacy notice')

  await page.getByTestId('site-footer').getByRole('link', { name: 'Community guidelines' }).click()
  await expect(page).toHaveURL(/\/guidelines$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Community guidelines')
})

test('an unknown URL shows a page-not-found page with a way back', async ({ page }) => {
  await page.goto('/no/such/page')
  await expect(page).toHaveTitle('Page not found · Linear A Workbench')
  await expect(page.getByRole('main').getByRole('heading', { level: 1 })).toHaveText('Page not found')
  await page.getByRole('main').getByRole('link', { name: 'Tablets' }).click()
  await expect(page).toHaveURL(/\/tablets$/)
})
