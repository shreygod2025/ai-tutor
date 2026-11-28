-- Which reader turned the PDF into the lesson's pages. A version is the PDF's bytes, so
-- a better reader cannot make a new version; publishing the same PDF again after the
-- reader changed reads it again under the same version. '' is a row read before this
-- was recorded: the next publish reads it again.
ALTER TABLE lessons ADD COLUMN IF NOT EXISTS extractor_version text NOT NULL DEFAULT '';
