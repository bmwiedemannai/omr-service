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


class Config:
    def __init__(self, path):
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
        # [users]: name = token
        self.users = {}
        if cp.has_section("users"):
            for name, token in cp["users"].items():
                if len(token) < 16:
                    raise ValueError(f"[users] {name}: a token needs at least 16 characters")
                self.users[token] = name
        if not self.users:
            raise ValueError("no [users] section: the service refuses to run without a token")
        self.engines = {}
        for sec in cp.sections():
            if sec.startswith("engine "):
                name = sec.split(None, 1)[1].strip()
                self.engines[name] = Engine(name, cp[sec])

    def engine(self, name):
        if name not in self.engines:
            raise ValueError(f"no [engine {name}] in the configuration")
        return self.engines[name]
