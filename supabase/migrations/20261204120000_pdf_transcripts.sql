alter type public.transcript_source add value if not exists 'pdf';

alter table public.transcripts
  drop constraint transcripts_source_data_chk,
  add constraint transcripts_source_data_chk check (
    (source = 'paste' and canonical_text is not null)
    or
    (source::text in ('txt', 'vtt', 'srt', 'docx', 'audio', 'pdf')
      and (storage_path is not null or canonical_text is not null))
  );

update storage.buckets
set allowed_mime_types = array_append(allowed_mime_types, 'application/pdf')
where id = 'meeting-transcripts'
  and not ('application/pdf' = any(allowed_mime_types));

notify pgrst, 'reload schema';
