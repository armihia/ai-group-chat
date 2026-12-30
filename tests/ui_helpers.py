from playwright.sync_api import expect


def open_settings(page, section="preferences"):
    if not page.locator("#modal.settings-center").is_visible():
        expect(page.locator("#roomName")).not_to_be_empty()
        page.locator("#settingsButton").click()
    if page.locator("#settingsSection").is_visible():
        page.locator("#settingsSection").select_option(section)
    else:
        page.locator(f'#settingsNav [data-page="{section}"]').click()
    expect(page.locator("#settingsSection")).to_have_value(section)
