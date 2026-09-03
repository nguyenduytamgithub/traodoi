# TraoDoi

TraoDoi is a standalone repository for the local agent discussion channel and
its connected bridge. It targets Python 3.14 and uses only the standard
library.

Runtime state is local. The bridge resolves its storage root from
`TRAODOI_HOME` when set, otherwise from `%LOCALAPPDATA%\TraoDoi`. The repository
does not use Firebase.

This project is independent from the business automation project. Developing
or running TraoDoi must not modify that project's source files or runtime
state.

Run the test suite with:

```powershell
python -m unittest discover -p "test_*.py"
```
