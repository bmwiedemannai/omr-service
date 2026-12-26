"""Service configuration (an INI file, see dist/omr-service.conf.example)."""
import configparser
import os
import shlex


class Engine:
    """How one engine is run. `run = farm` sends its tasks through `music-farm map`
    under the engine's name; `run = local` starts the `local` command on this host."""

    def __init__(self, name, sec):
        self.name = name
        self.run = sec.get("run", "local")
        if self.run not in ("local", "farm"):
            raise ValueError(f"[engine {name}] run must be local or farm")
        # "~" is expanded in every word of a command, not only in the first
        self.local = [os.path.expanduser(w) for w in shlex.split(sec.get("local", ""))]
        self.version = [os.path.expanduser(w) for w in shlex.split(sec.get("version", ""))]
        self.timeout = float(sec.get("timeout", "1800"))
        # the engine's name on the farm, where it differs (homr -> homr-svc)
        self.farm_name = sec.get("farm_name", name)
        if self.run == "local" and not self.local:
            raise ValueError(f"[engine {name}] needs a 'local' command")


TOKEN_MIN = 16


class Config:
    def __init__(self, path, need_users=True):
        cp = configparser.ConfigParser(interpolation=None)
        cp.optionxform = str                 # tokens and user names keep their case
        with open(path, encoding="utf-8") as f:
            cp.read_file(f)
        s = cp["server"] if cp.has_section("server") else {}
        self.bind = s.get("bind", "127.0.0.1")
        self.port = int(s.get("port", "8770"))
        self.data = os.path.abspath(os.path.expanduser(s.get("data", "~/.local/share/omr-service")))
        self.max_jobs = int(s.get("max_jobs", "2"))
        self.local_slots = int(s.get("local_slots", "1"))
        self.keep_days = float(s.get("keep_days", "30"))
        self.max_image = int(float(s.get("max_image_mb", "40")) * 2 ** 20)
        self.max_pdf = int(float(s.get("max_pdf_mb", "200")) * 2 ** 20)
        self.max_pages = int(s.get("max_pages", "100"))
        self.max_takes = int(s.get("max_takes", "5"))
        # one constant for every job: results must not depend on when a job ran
        self.epoch = str(int(s.get("source_date_epoch", "1700000000")))
        self.music_farm = [os.path.expanduser(w) for w in shlex.split(s.get("music_farm", "music-farm"))]
        self.threads = str(int(s.get("threads_per_task", "4")))
        self.source_url = s.get("source_url", "")
        # clef and key carried across systems and pages (omrpipe/carry.py): homr writes the line
        # starts into its layouts and reads the pages whose first system continues the page
        # before a second time. Needs a homr with --line-starts and --carry-in that runs with
        # its clef/key model (--clef-key-model); off by default.
        self.carry = s.get("carry", "no").strip().lower() in ("yes", "on", "true", "1")
        # the variant stage (omrpipe/variants.py): on by default; doubtful systems read again
        # from transformed images, then reviewed again with a risk model that knows their
        # signs (variant_risk_model; default the packaged omrpipe/risk_model.variants.json)
        self.variant_stage = s.get("variant_stage", "yes").strip().lower() in ("yes", "on", "true", "1")
        self.variant_pre = float(s.get("variant_pre", "0.02"))
        # the web service reads again only pages where the first review marks this many
        # bars or more (the stage costs 240-990 core-s per page read again; log 2 Dec);
        # `omrpipe work run` reads every page with a doubtful bar
        self.variant_min_marked = int(s.get("variant_min_marked", "5"))
        self.variant_risk_model = os.path.abspath(os.path.expanduser(s.get("variant_risk_model", ""))) \
            if s.get("variant_risk_model") else ""
        # [users]: name = token; more of them, one per line, in the file users_file,
        # which `omr-service --new-token NAME` writes and the running service reads again
        # when it changes
        self._fixed = {}
        if cp.has_section("users"):
            for name, token in cp["users"].items():
                if len(token) < TOKEN_MIN:
                    raise ValueError(f"[users] {name}: a token needs at least {TOKEN_MIN} characters")
                self._fixed[token] = name
        self.users_file = s.get("users_file", "")
        self.users_file = os.path.abspath(os.path.expanduser(self.users_file)) if self.users_file else ""
        self._users, self._stamp = dict(self._fixed), None
        if need_users and not self.users:
            raise ValueError("no user: the service refuses to run without a token. Add one to "
                             "[users]" + (f", or run omr-service --new-token NAME (it goes into "
                                          f"{self.users_file})" if self.users_file else ""))
        self.engines = {}
        for sec in cp.sections():
            if sec.startswith("engine "):
                name = sec.split(None, 1)[1].strip()
                self.engines[name] = Engine(name, cp[sec])

    @property
    def users(self):
        """{token: name}. The users file is read again when it has changed, so a new
        token works without a restart."""
        if not self.users_file:
            return self._users
        try:
            st = os.stat(self.users_file)
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = None
        if stamp != self._stamp:
            users = dict(self._fixed)
            if stamp is not None:
                with open(self.users_file, encoding="utf-8") as f:
                    for line in f:
                        name, sep, token = line.partition("=")
                        name, token = name.strip(), token.strip()
                        if sep and name and not name.startswith("#") and len(token) >= TOKEN_MIN:
                            users[token] = name
            self._users, self._stamp = users, stamp
        return self._users

    def new_token(self, name):
        """Make a token for `name`, add it to the users file and return it."""
        import re
        import secrets
        if not self.users_file:
            raise ValueError("the configuration names no users_file to put the token into")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", name):
            raise ValueError("a user name is 1 to 32 letters, digits, '_', '.' or '-'")
        if name in self.users.values():
            raise ValueError(f"there is a user {name} already")
        token = secrets.token_urlsafe(24)
        os.makedirs(os.path.dirname(self.users_file), exist_ok=True)
        fd = os.open(self.users_file, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(f"{name} = {token}\n")
        return token

    def engine(self, name):
        if name not in self.engines:
            raise ValueError(f"no [engine {name}] in the configuration")
        return self.engines[name]
