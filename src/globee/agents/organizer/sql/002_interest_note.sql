-- 운영시간과 메모. 가는 날에 맞는지, 예산에 맞는지 볼 때 쓴다.
alter table organizer_interests add column note text not null default '';
