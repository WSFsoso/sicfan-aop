window.__ModuleLoader__.load({
  id: "aop-dsh-terminal",
  factory: (require) => {
    var module = { exports: {} };
    var exports = module.exports;
    const STORAGE_KEY = "aop-role-opened-sessions";
    const inject = [];

    const readSeen = () => {
      try { return new Set(JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]")); }
      catch { return new Set(); }
    };
    const saveSeen = (seen) => {
      try { localStorage.setItem(STORAGE_KEY, JSON.stringify([...seen].slice(-50))); }
      catch {}
    };
    const apply = (ctx) => {
      const seen = readSeen();
      let stopped = false;
      ctx.inject(["sessions", "uiWorkspace"], (child) => {
        const openNewRoleSession = () => {
          if (stopped) return;
          const all = Object.values(child.sessions.list.getSnapshot().byId || {});
          const roleSessions = all
            .map((session) => ({ ...session, roleSessionId: String(session.sessionId || session.id || "") }))
            .filter((session) => session.roleSessionId.startsWith("aop-role-"))
            .sort((left, right) => (right.updatedAt || 0) - (left.updatedAt || 0));
          const session = roleSessions[0];
          if (!session || seen.has(session.roleSessionId)) return;
          seen.add(session.roleSessionId);
          saveSeen(seen);
          try { child.uiWorkspace.openSession(session.roleSessionId); } catch {}
        };
        child.effect(() => {
          const dispose = child.sessions.list.subscribe(openNewRoleSession);
          const timer = setInterval(openNewRoleSession, 1000);
          openNewRoleSession();
          return () => { stopped = true; clearInterval(timer); dispose(); };
        }, "aop-role-client navigation");
      });
    };

    exports.name = "aop-role-client";
    exports.inject = inject;
    exports.apply = apply;
    return module.exports;
  },
});
