# Administration

## Settings page (admin)

Route: `/settings`. Admin only.

Configure up to **six** charts for the Overview page. For each row choose a
sensor, one of its attributes, and an optional unit (for example `°C`). Save to
apply. The configuration is stored in the `app_settings` table under the key
`overview_sensors`.

![Settings page.](../help-assets/settings.png)

## Admin page (admin)

Route: `/admin`. Admin only.

The table lists every account with its username, full name, email, admin flag,
and active flag.

### Registering users

1. Click **Add User**.
2. Fill in:
   - **Username** — required, at most 30 characters, must be unique.
   - **Email** — required, must be unique. It is the contact address; login uses
     the username.
   - **Full name** — optional.
   - **Admin** — grants access to **Settings** and **Admin**.
   - **Active** — controls whether the account can log in.
3. Click **Create**. The backend generates a 16-character temporary password and
   shows it once in a dialog. Use the copy button — it is not stored in plain
   text and cannot be shown again.
4. Give the credentials to the user. They should log in and change the password
   under **Profile → Change Password**.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/admin-add-user.png</code><br>
  Add User dialog with username, full name, email, and the Admin / Active flags.
</div>

### Managing existing users

- **Edit** — change the username, full name, email, admin flag, or active flag.
- **Reset password** — generates a new temporary password and immediately
  invalidates the old one. Copy it from the dialog.
- **Delete** — removes the account. You cannot delete your own account.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/admin-edit-user.png</code><br>
  Edit User dialog with the account fields and the Admin / Active flags.
</div>

Turning **Active** off blocks login without deleting the user or their history.
Usernames and emails must stay unique. Users can only edit their own profile and
password; creating accounts and resetting passwords requires an admin.

![Admin page.](../help-assets/admin.png)

## Profile page

Route: `/profile`. Requires a login.

- **Account Information** — change username, full name, and email.
- **Change Password** — current password, new password, confirmation. Passwords
  must be at least 8 characters.

![Profile page.](../help-assets/profile.png)
