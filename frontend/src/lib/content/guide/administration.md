# Administration

## Settings page (admin)

Route: `/settings`. Admin only.

Configure up to **six** charts for the Overview page. For each row choose a
sensor, one of its attributes, and an optional unit (for example `°C`). Save to
apply. The configuration is stored in the `app_settings` table under the key
`overview_sensors`.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/settings.png</code><br>
  Settings page with two Overview chart rows.
</div>

## Admin page (admin)

Route: `/admin`. Admin only.

The user table shows username, full name, email, admin flag, and active flag.

- **Add User** — creates a user with a generated temporary password. The
  password is shown once; copy it and give it to the user.
- **Edit** — change username, full name, email, admin, and active flags.
- **Reset password** — generates a new temporary password, shown once.
- **Delete** — removes the user. You cannot delete your own account.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/admin.png</code><br>
  Admin page with a few users and the Add User button.
</div>

## Profile page

Route: `/profile`. Requires a login.

- **Account Information** — change username, full name, and email.
- **Change Password** — current password, new password, confirmation. Passwords
  must be at least 8 characters.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/profile.png</code><br>
  Profile page with the account form and change-password card.
</div>
