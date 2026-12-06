-- How a turn of the chat arrived: said in a voice conversation ('voice') or typed (null).
-- A property of the turn itself, in the same table as every other turn - not a separate log.
-- The audio is never stored; only the text (owner's decision, 2026-12-07).
-- Safe to run twice. Until it is applied, spoken turns are still stored, without the mark.
alter table client_communications add column if not exists via text;
