-- TCY's catalogue is category -> topic -> student. A lesson is one topic's PDF, so the
-- lesson row carries the category it was published under (TCY's primary key and name,
-- both as text), and a session keeps the category and topic it was taught under so the
-- cost export can group spend by exam. Neither is learner data: both survive an erasure.
ALTER TABLE lessons ADD COLUMN IF NOT EXISTS category_id   text NOT NULL DEFAULT '';
ALTER TABLE lessons ADD COLUMN IF NOT EXISTS category_name text NOT NULL DEFAULT '';
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS category_id   VARCHAR(255);
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS category_name VARCHAR(255);
