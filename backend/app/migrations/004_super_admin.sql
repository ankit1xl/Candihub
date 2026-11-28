-- Three account types: one super admin (platform settings and accounts), recruiters (day-to-day work,
-- what "admin" could do before minus settings and accounts) and viewers ("User": read-only).

ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;

-- The longest-standing active admin becomes the super admin; any other admins become recruiters.
UPDATE users SET role = 'super_admin'
WHERE id = (SELECT id FROM users WHERE role = 'admin' ORDER BY is_active DESC, created_at, id LIMIT 1);
UPDATE users SET role = 'recruiter' WHERE role = 'admin';

ALTER TABLE users ADD CONSTRAINT users_role_check CHECK (role IN ('super_admin', 'recruiter', 'viewer'));

-- There can only ever be one super admin.
CREATE UNIQUE INDEX users_one_super_admin_uq ON users ((role)) WHERE role = 'super_admin';
