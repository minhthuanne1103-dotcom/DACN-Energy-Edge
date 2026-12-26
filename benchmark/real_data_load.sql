
DROP TABLE IF EXISTS real_data_scores;
DROP TABLE IF EXISTS real_data_eval;
CREATE TABLE real_data_scores (
  ts TIMESTAMPTZ NOT NULL, p_kw DOUBLE PRECISION, voltage DOUBLE PRECISION, current_a DOUBLE PRECISION,
  pf DOUBLE PRECISION, ai_score DOUBLE PRECISION, ai_flag INT, injected_type TEXT);
CREATE TABLE real_data_eval (section TEXT, name TEXT, value DOUBLE PRECISION, note TEXT);
CREATE INDEX ON real_data_scores (ts);
