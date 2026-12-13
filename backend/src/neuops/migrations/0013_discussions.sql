CREATE TABLE discussions (
    id TEXT PRIMARY KEY,
    author_id TEXT NOT NULL REFERENCES users(id),
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    poll_type TEXT NOT NULL CHECK (poll_type IN ('none', 'single', 'multiple', 'text')),
    prompt TEXT NOT NULL DEFAULT '',
    answer_required INTEGER NOT NULL DEFAULT 0 CHECK (answer_required IN (0, 1)),
    pinned INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    created_at REAL NOT NULL,
    deadline REAL,
    closed_at REAL,
    conclusion TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_discussions_order ON discussions(pinned DESC, created_at DESC, id);

CREATE TABLE discussion_options (
    discussion_id TEXT NOT NULL REFERENCES discussions(id) ON DELETE CASCADE,
    id INTEGER NOT NULL,
    label TEXT NOT NULL,
    PRIMARY KEY (discussion_id, id)
);

CREATE TABLE discussion_votes (
    discussion_id TEXT NOT NULL REFERENCES discussions(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id),
    answer TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (discussion_id, user_id)
);

CREATE TABLE discussion_choices (
    discussion_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    option_id INTEGER NOT NULL,
    PRIMARY KEY (discussion_id, user_id, option_id),
    FOREIGN KEY (discussion_id, user_id)
        REFERENCES discussion_votes(discussion_id, user_id) ON DELETE CASCADE,
    FOREIGN KEY (discussion_id, option_id)
        REFERENCES discussion_options(discussion_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_discussion_choices_option ON discussion_choices(discussion_id, option_id);

CREATE TABLE discussion_comments (
    id TEXT PRIMARY KEY,
    discussion_id TEXT NOT NULL REFERENCES discussions(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id),
    body TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX idx_discussion_comments_time ON discussion_comments(discussion_id, created_at DESC, id);
