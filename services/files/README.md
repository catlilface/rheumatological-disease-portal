# Files

На новой установке отчёты и защищённые чтения обслуживает [Documents](../documents/README.md) с миграциями этой БД. Python-процесс ниже оставлен только для изолированных legacy-проверок.

Сейчас каркас написан на Python; язык итоговой реализации открыт для обсуждения.
`files:50051` регистрирует [FilesQueryService](../../contracts/grpc/v1/files.proto) и gRPC Health. Оба метода возвращают `PERMISSION_DENIED`; файл или ссылка без проверки прав не выдаются. В рабочем стеке Reporting пишет PDF в filer `seaweedfs:8888`, Documents читает объекты после проверки доступа; браузер и BFF не подключены к filer.

[Запуск стенда](../../infra/README.md)
