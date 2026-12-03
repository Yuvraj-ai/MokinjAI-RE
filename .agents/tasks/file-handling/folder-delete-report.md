# Folder delete fix: remaining delete_file callers in backend/app

- backend/app/routers/files.py (folder delete, was line 261): CONVERTED. Now writes StoragePurge rows in the delete transaction and queues purge_in_background (delete_all_versions). No delete_file call remains in that route.
- backend/app/routers/files.py:389 (_persist_document): LEFT. Upload rollback when the row commit fails; area e design.
- backend/app/services/document_import.py:115 (_delete_quietly, used at lines 87 and 93): LEFT. Import rollback (racing import or failed commit), not user data deletion.
- backend/app/services/storage/base.py:35, filesystem.py:43 and :50, s3.py:71: LEFT. Backend definitions and the filesystem delegate, not callers.

Suite: 2730 passed, 24 skipped, 0 failed.
