"""The security and silent-failure leads of tools/review_preflight.py."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import cli_contract  # noqa: E402
import linear_time  # noqa: E402
import review_preflight as rp  # noqa: E402
from review_repo import Repo, git, init_repo, write  # noqa: E402


class TestLeads(Repo, unittest.TestCase):
    def test_security_and_silent_failure_leads_skip_tests_and_docs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "README.md", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")

            write(
                root / "src/worker.py",
                "import pickle, subprocess, yaml\n"
                "subprocess.run(cmd, shell=True)\n"
                "pickle.loads(raw)\n"
                "yaml.load(text)\n"
                "eval(expr)\n"
                "try:\n"
                "    do_work()\n"
                "except Exception: pass\n",
            )
            write(
                root / "src/view.tsx",
                "const x = <div dangerouslySetInnerHTML={{__html: s}} />;\n"
                "try { f(); } catch (err) {}\n",
            )
            write(
                root / "src/bare.py",
                "try:\n"
                "    g()\n"
                "except:\n"
                "    pass\n",
            )
            # Test and markdown files must NOT emit leads
            write(root / "tests/test_worker.py", "eval('1')\nexcept Exception: pass\n")
            write(root / "docs/notes.md", "subprocess.run(cmd, shell=True)\ncatch (e) {}\n")

            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 0, out)
            data = json.loads(out)
            sec_kinds = {(i["file"], i["kind"]) for i in data["security_hazards"]}
            self.assertIn(("src/worker.py", "subprocess shell=True"), sec_kinds)
            self.assertIn(("src/worker.py", "pickle.loads deserialization"), sec_kinds)
            self.assertIn(("src/worker.py", "unsafe yaml.load without SafeLoader"), sec_kinds)
            self.assertIn(("src/worker.py", "dynamic eval/exec call"), sec_kinds)
            self.assertIn(("src/view.tsx", "dangerouslySetInnerHTML"), sec_kinds)
            self.assertFalse(any(f.startswith(("tests/", "docs/")) for f, _ in sec_kinds))

            sil_kinds = {(i["file"], i["kind"]) for i in data["silent_failures"]}
            self.assertIn(("src/worker.py", "except: pass"), sil_kinds)
            self.assertIn(("src/view.tsx", "empty catch block"), sil_kinds)
            self.assertIn(("src/bare.py", "bare except: pass"), sil_kinds)
            self.assertFalse(any(f.startswith(("tests/", "docs/")) for f, _ in sil_kinds))

            code_h, out_h = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root)])
            self.assertEqual(code_h, 0, out_h)
            self.assertIn("review-preflight: security leads (5):", out_h)
            self.assertIn("review-preflight: silent-failure leads (3):", out_h)

    def _silent(self, files, before=()):
        """The (kind, snippet) of each silent-failure lead in FILES, a list of
        (name, text), when they are added to a repo that has those BEFORE."""
        root = self._repo()
        for number, (name, text) in enumerate(before):
            write(root / str(number) / name, text)
        git(root, "add", "-A")
        git(root, "commit", "--allow-empty", "-m", "before")
        for number, (name, text) in enumerate(files):
            write(root / str(number) / name, text)
        leads = rp.run("HEAD", root=root)[0]["silent_failures"]
        git(root, "add", "-A")
        self.assertCountEqual(rp.run("HEAD", root=root)[0]["silent_failures"], leads)
        return [[(lead["kind"], lead["snippet"]) for lead in leads if lead["file"] == f"{number}/{name}"]
                for number, (name, _) in enumerate(files)]

    def test_an_error_dropped_over_more_than_one_line_is_a_lead(self):
        block, passed, promise, rescue = "empty catch block", "except: pass", "empty promise catch", "rescue of any error into nothing"
        cases = (
                ("a.py", "try:\n    f()\nexcept Exception:\n    pass\n", (passed, "except Exception:")),
                ("a.py", "try:\r\n    f()\r\nexcept Exception:\r\n    pass\r\n", (passed, "except Exception:")),
                ("a.py", "except:\n  \n    pass\n", ("bare except: pass", "except:")),
                ("A.java", "} catch (E e) {\n" + "        \n" * 50 + "}\n", (block, "} catch (E e) {")),
                ("a.py", "except BaseException as err:  # noqa\n\n    pass  # fine\n", (passed, "except BaseException as err:  # noqa")),
                ("a.py", "except Exception as err: pass\n", (passed, "except Exception as err: pass")),
                ("a.py", "except Exception:\n    ...\n", (passed, "except Exception:")),
                ("a.py", "with contextlib.suppress(Exception):\n    f()\n", (passed, "with contextlib.suppress(Exception):")),
                ("a.py", "except FileNotFoundError:\n    pass\n", None),
                ("a.py", "except Exception:\n    # The cache is optional.\n    pass\n", None),
                ("a.py", "except Exception:\n    passed = False\n", None),
                ("a.py", "except Exception:\n    log.exception('x')\n", None),
                ("A.java", "} catch (IOException e) {\n}\n", (block, "} catch (IOException e) {")),
                ("a.cs", "    catch (Exception)\n    {\n    }\n", (block, "catch (Exception)")),
                ("a.cs", "    catch\n    {\n    }\n", (block, "catch")),
                ("a.php", "} catch (\\Exception $e) {\n\n}\n", (block, "} catch (\\Exception $e) {")),
                ("a.ts", "} catch {\n  // Not there yet.\n}\n", None),
                ("a.ts", "} catch (err) {\n  report(err);\n}\n", None),
                ("a.ts", "send().catch(() => {});\n", (promise, "send().catch(() => {});")),
                ("a.js", "send().catch(function (err) {\n});\n", (promise, "send().catch(function (err) {")),
                ("a.ts", "send().catch((_err: unknown) => {})\n", (promise, "send().catch((_err: unknown) => {})")),
                ("a.ts", "send().catch(() => ({}));\n", None),
                ("a.rb", "name = user.name rescue nil\n", (rescue, "name = user.name rescue nil")),
                ("a.rb", "rescue => e\nend\n", (rescue, "rescue => e")),
                ("a.rb", "rescue StandardError\n  nil\nend\n", (rescue, "rescue StandardError")),
                ("a.rb", "rescue NotFound\nend\n", None),
                ("a.rb", "rescue => e\n  log(e)\nend\n", None),
                ("a.txt", "except Exception:\n    pass\n", None),
                ("bin/deploy", "except Exception: pass\n", (passed, "except Exception: pass")),
                ("a.pyw", "with suppress(BaseException):\n", (passed, "with suppress(BaseException):")),
                ("a.py", "    # never use suppress(Exception) here\n", None),
                ("Gemfile", "rescue Exception\nend\n", (rescue, "rescue Exception")),
                ("a.rb", "  # never write x rescue nil\n", None),
                ("a.kt", "flow().catch { }.collect()\n", (block, "flow().catch { }.collect()")),
                ("a.swift", "p\n  .catch {\n  }\n", (block, ".catch {")),
                ("a.ts", "// nothing to catch\n{\n}\n", None),
                ("a.ts", " * p.catch(() => {})\n// p.catch(() => {})\np.catch(async $e => {})\n", (promise, "p.catch(async $e => {})")),
                ("a.ts", "p.catch((): void => {});\n", (promise, "p.catch((): void => {});")),
                ("a.js", "p.catch(function () {}.bind(this));\n", (promise, "p.catch(function () {}.bind(this));")),
                ("a.cc", "#define TRY(x) try { x; } catch (...) {}\n", (block, "#define TRY(x) try { x; } catch (...) {}")),
                ("a.cc", "#  define TRY(x) try { x; } catch (...) {}\n", (block, "#  define TRY(x) try { x; } catch (...) {}")),
                ("a.php", "#[Pure] function f() { try { g(); } catch (E $e) {} }\n",
                 (block, "#[Pure] function f() { try { g(); } catch (E $e) {} }")),
                ("a.js", "/* istanbul ignore next */ try { f() } catch (e) {}\n", (block, "/* istanbul ignore next */ try { f() } catch (e) {}")),
                ("a.js", "/** @license MIT */ !function(){try{a()}catch(e){}}()\n", (block, "/** @license MIT */ !function(){try{a()}catch(e){}}()")),
                ("a.js", " * the end */ try { f() } catch (e) {}\n", (block, "* the end */ try { f() } catch (e) {}")),
                ("a.js", " */ try { f() } catch (e) {}\n", (block, "*/ try { f() } catch (e) {}")),
                ("a.js", "// try { f() } catch (e) {}\n * try { f() } catch (e) {}\n", None),
                ("a.js", "p.catch (function () {});\n", (promise, "p.catch (function () {});")),
                ("a.js", "p.catch(function $noop() {});\n", (promise, "p.catch(function $noop() {});")),
                ("a.ts", "p.catch((e: Error): Promise<void> => {});\n", (promise, "p.catch((e: Error): Promise<void> => {});")),
                ("a.ts", "p.catch((): Promise<{}> => load());\np.catch((e): {} => report(e));\n", None),
                ("a.ts", "p.catch\n(e)\n{\n}\n", None))
        for (name, text, expected), found in zip(cases, self._silent([case[:2] for case in cases]), strict=True):
            with self.subTest(name=name, text=text):
                self.assertEqual(found, [expected] if expected else [])

    def test_a_lead_says_its_line_and_the_lines_of_the_others(self):
        root = self._repo()
        write(root / "old.py", "".join(f"x{n} = {n}\n" for n in range(20)))
        git(root, "add", ".")
        git(root, "commit", "-m", "old")
        lines = (root / "old.py").read_text(encoding="utf-8").splitlines()
        lines[4] = "os.system(first)"
        lines[9:9] = ["", "os.system(second)", "try:", "", "    f()", "except Exception:", "", "    pass", "except:", "    pass"]
        lines += ["except Exception:", "    pass", "os.system(third)"]
        write(root / "old.py", "\n".join(lines) + "\n")
        write(root / "new.js", "\ntry { f() } catch {}\n" + "node.innerHTML = a; node.outerHTML = b;\n" * 9)
        for add in (False, True):
            if add:
                git(root, "add", ".")
            model = rp.run("HEAD", root=root)[0]
            shell, html = "shell command from a string", "HTML written from code"
            self.assertCountEqual(model["security_hazards"], [
                {"file": "old.py", "kind": shell, "snippet": "os.system(first)", "line": 5, "also": [11, 33]},
                {"file": "new.js", "kind": html, "snippet": "node.innerHTML = a; node.outerHTML = b;", "line": 3, "also": [4, 5, 6, 7, 8, 9, 10, 11]}])
            self.assertCountEqual([(lead["file"], lead["kind"], lead["line"], lead["also"]) for lead in model["silent_failures"]], [
                ("old.py", "except: pass", 15, [31]), ("old.py", "bare except: pass", 18, []), ("new.js", "empty catch block", 2, [])])
        # The first form is found in one line and the second in two.
        write(root / "two.py", "except:  pass\nx = 1\nwith suppress(Exception):\n    f()\nexcept: pass\n")
        self.assertEqual([(lead["line"], lead["also"]) for lead in rp.run("HEAD", root=root)[0]["silent_failures"] if lead["file"] == "two.py"], [(1, [3, 5])])
        out = cli_contract.capture(rp.main, ["HEAD", "--root", str(root)])[1]
        self.assertIn(f"  old.py:5: {shell} — os.system(first) (also line 11, 33)\n", out)
        self.assertIn(f"  new.js:3: {html} — node.innerHTML = a; node.outerHTML = b; (also line 4, 5, 6, 7, 8 and 3 more)\n", out)
        self.assertIn("  old.py:18: bare except: pass — except:\n", out)

    def test_the_line_of_a_lead_holds_where_a_diff_is_odd(self):
        root = self._repo()
        write(root / "cr.py", "x = 1\n")
        write(root / "head.py", "def f(a=1 +7):\n" + "    x = 1\n" * 9)
        git(root, "add", ".")
        git(root, "commit", "-m", "old")
        (root / "cr.py").write_bytes(b"x = 1\nprog = '\r@@ 50%'\nos.system(a)\n")
        write(root / "head.py", "def f(a=1 +7):\n" + "    x = 1\n" * 8 + "    os.system(a)\n")
        write(root / "bare.py", "try: f()\nexcept:\n    g()\n\n" + "eval(a)\n" * 6)
        write(root / "last.py", "try: f()\nexcept:\n")
        write(root / "next.py", "\n\npassword = 'hunter2hunter9zz'\nexcept:\n")
        model = rp.run("HEAD", root=root)[0]
        self.assertCountEqual([(lead["file"], lead["line"], len(lead["also"])) for lead in model["security_hazards"] + model["silent_failures"]],
                              [("cr.py", 3, 0), ("head.py", 10, 0), ("bare.py", 2, 0), ("bare.py", 5, 5), ("last.py", 2, 0), ("next.py", 3, 0), ("next.py", 4, 0)])
        self.assertIn(" (also line 6, 7, 8, 9, 10)\n", cli_contract.capture(rp.main, ["HEAD", "--root", str(root)])[1])

    def test_a_silent_failure_needs_lines_that_are_next_to_each_other(self):
        rest = "".join(f"    x{n}()\n" for n in range(5))
        cases = (  # name, before, after, leads
            ("A.java", "} catch (A e) {\n" + rest + "  }\n", "} catch (B e) {\n" + rest + "}\n", []),
            ("a.py", "except A:\n" + rest + "x\n", "except Exception:\n" + rest + "pass\n", []),
            ("a.py", "except A:\n" + rest + "x\n", "except:\n" + rest + "pass\n", [("bare except:", "except:")]),
            # Only the rest of the block is new.
            ("a.py", "except Exception:\n    log()\n", "except Exception:\n    pass\n", []))
        found = self._silent([(name, after) for name, _, after, _ in cases], [(name, before) for name, before, _, _ in cases])
        self.assertEqual(found, [leads for *_, leads in cases])

    def test_a_security_lead_is_found_in_other_languages(self):
        tls, load, html, shell, sql, run = (
            "TLS verification disabled", "unsafe deserialization", "HTML written from code", "shell command from a string",
            "SQL built from strings", "dynamic eval/exec call")
        cases = (
            ("a.js", "const agent = new https.Agent({ rejectUnauthorized: false });", tls),
            ("a.ts", "process.env.NODE_TLS_REJECT_UNAUTHORIZED = '0';", tls),
            ("a.js", "process.env['NODE_TLS_REJECT_UNAUTHORIZED'] = 0;", tls),
            ("a.sh", "export NODE_TLS_REJECT_UNAUTHORIZED=0", tls),
            ("a.go", "TLSClientConfig: &tls.Config{InsecureSkipVerify: true},", tls),
            ("a.go", "conf.InsecureSkipVerify = true", tls),
            ("a.rb", "http.verify_mode = OpenSSL::SSL::VERIFY_NONE", tls),
            ("a.php", "curl_setopt($ch, CURLOPT_SSL_VERIFYPEER, false);", tls),
            ("a.py", "context.verify_mode = ssl.CERT_NONE", tls),
            ("a.py", "pool = PoolManager(cert_reqs='CERT_NONE')", tls),
            ("a.py", "context = ssl._create_unverified_context()", tls),
            ("a.rs", "let c = Client::builder().danger_accept_invalid_certs(true);", tls),
            ("a.py", "if context.verify_mode == ssl.CERT_NONE:", None),
            ("a.js", "rejectUnauthorized: true,", None),
            ("a.js", "strict: secure ? !!options.rejectUnauthorized : false,", None),
            ("a.py", "data = pickle.load(handle)", load),
            ("a.py", "data = yaml.load(text, Loader=yaml.Loader)", load),
            ("a.py", "data = yaml.load(text, Loader=yaml.SafeLoader)", None),
            ("a.js", "const data = yaml.load(text);", None),
            ("a.py", "data = yaml.load(text)", "unsafe yaml.load without SafeLoader"),
            ("a.rb", "data = Marshal.load(body)", load),
            ("a.php", "$data = unserialize($_COOKIE['x']);", load),
            ("a.php", "$data = unserialize($x, ['allowed_classes' => false]);", None),
            ("a.js", "node.innerHTML = name;", html),
            ("a.js", "node.innerHTML += `<b>${name}</b>`;", html),
            ("a.js", "node.innerHTML = '';", None),
            ("a.js", "node.innerHTML = '<b>fixed</b>';", None),
            ("a.js", "if (node.innerHTML == name) {}", None),
            ("a.js", "node.insertAdjacentHTML('beforeend', html);", html),
            ("a.vue", '<p v-html="text"></p>', html),
            ("a.svelte", "<p>{@html text}</p>", html),
            ("a.ts", "this.sanitizer.bypassSecurityTrustHtml(text)", html),
            ("a.py", "return mark_safe(text)", html),
            ("a.rb", "text.html_safe", html),
            ("a.py", "os.system(command)", shell),
            ("a.js", "spawn(name, args, { shell: true });", shell),
            ("a.js", "execSync(`git log ${ref}`);", shell),
            ("a.js", "execSync('git status');", None),
            ("a.php", "echo shell_exec($command);", shell),
            ("a.py", 'cur.execute(f"SELECT * FROM t WHERE id = {key}")', sql),
            ("a.py", 'cur.execute("SELECT * FROM t WHERE id = %s" % key)', sql),
            ("a.py", 'cur.execute("SELECT * FROM t WHERE id = {}".format(key))', sql),
            ("a.py", 'cur.execute("SELECT * FROM t WHERE id = %s", (key,))', None),
            ("a.py", 'cur.execute(f"SELECT 1")', None),
            ("a.ts", "db.query(`select * from t where id = ${id}`);", sql),
            ("a.ts", "db.query('select * from t where id = ' + id);", sql),
            ("a.ts", "db.query('select * from t where id = $1', [id]);", None),
            ("a.ts", "sql`select * from t where id = ${id}`;", None),
            ("a.ts", "prisma.$queryRawUnsafe(text);", sql),
            ("a.java", 'st.executeQuery("SELECT * FROM t WHERE id = " + id);', sql),
            ("a.ts", "client.query(`users/${id}`);", None),
            ("a.mjs", "eval(text);", run),
            ("a.js", "const f = new Function('a', text);", run),
            ("a.php", "eval($text);", run),
            ("a.js", """const el = document.querySelector(`select[name="${name}"]`);""", None),
            ("a.js", """document.querySelector('select[name="' + name + '"]')""", None),
            ("a.js", 'form.querySelectorAll("select " + cls)', None),
            ("a.tsx", "screen.queryByText(`Delete from ${name}`)", None),
            ("a.js", "cp.exec('create-react-app ' + name)", shell),
            ("a.js", "cp.exec(`create ${x}`)", shell),
            ("a.js", "child_process.exec('ls ' + folder, done);", shell),
            ("a.js", "require('child_process').exec(command);", shell),
            ("a.js", "require('node:child_process').exec(command);", shell),
            ("a.ts", "const { stdout } = await execAsync(`git log ${ref}`);", shell),
            ("a.ts", "await execPromise(command);", shell),
            ("a.js", "child_process.exec('git status', done);", None),
            ("a.js", "await execAsync('git status');", None),
            ("a.js", "const execAsync = promisify(exec);", None),
            ("a.js", "child_process.execFile('git', ['log', ref]);", None),
            ("a.js", "pattern.exec(text);", None),
            ("a.js", 'cp.exec("echo $HOME", done);', None),
            ("a.js", 'await execAsync("echo $HOME");', None),
            ("a.py", 'await asyncio.create_subprocess_shell("echo $HOME")', None),
            ("a.py", 'subprocess.run(["bash", "-c", r"ls \\d"])', None),
            ("a.py", 'subprocess.run(["bash", "-c", b"ls"])', None),
            ("a.py", 'subprocess.run(["bash", "-c", """ls"""])', None),
            ("a.py", 'subprocess.run(["bash", "-c", """', None),
            ("a.py", 'subprocess.run(["bash", "-c", f"""', shell),
            ("a.go", 'exec.Command("bash", "-c", `', None),
            ("Dockerfile", 'CMD ["/bin/sh", "-c", "a && \\', None),
            ("a.py", 'subprocess.run(["bash", "-c", "" + x])', shell),
            ("a.ts", 'await db.execAsync(`', None),
            ("a.ts", 'database.execAsync(schema);', None),
            ("a.ts", 'client.multi().get(k).execAsync();', None),
            ("a.ts", 'await execAsync();', None),
            ("a.ts", 'async execAsync(command: string) {', None),
            ("a.ts", 'public execAsync(command: string) {', None),
            ("a.js", 'async execAsync(command) {', None),
            ("a.ts", 'execAsync(command?: string): Promise<string>;', None),
            ("a.ts", 'await this.execAsync(command);', shell),
            ("a.py", "await asyncio.create_subprocess_shell(command)", shell),
            ("a.py", "async def create_subprocess_shell(command):", None),
            ("a.js", "async function execAsync(command) {", None),
            ("a.py", """check_output(["/bin/sh", "-c",""", None),
            ("a.py", "await asyncio.create_subprocess_shell('git status')", None),
            ("a.js", "spawn('sh', ['-c', command]);", shell),
            ("a.py", 'subprocess.run(["/bin/bash", "-c", f"ls {folder}"])', shell),
            ("a.py", 'subprocess.run(["bash", "-lc", "ls " + folder])', shell),
            ("a.go", 'exec.Command("sh", "-c", command)', shell),
            ("a.java", 'new ProcessBuilder("cmd.exe", "/c", command)', shell),
            ("a.go", 'exec.Command("sh", "-c", "echo $HOME")', None),
            ("a.js", "spawn('sh', ['-c', 'echo $HOME']);", None),
            ("a.js", "spawn('sh', ['build.sh', name]);", None),
            ("a.ts", "db.execute(sql.raw(text));", sql),
            ("a.ts", "Prisma.raw(`${column} DESC`)", sql),
            ("a.ts", "await sql.unsafe(text);", sql),
            ("a.js", "order: sequelize.literal(req.query.order)", sql),
            ("a.ts", "sql.raw('now()')", None),
            ("a.ts", "String.raw(text)", None),
            ("a.js", "[sequelize.literal(`(", None),
            ("a.ts", "await sql.unsafe(`", None),
            ("a.ts", "sql.raw(`CREATE TABLE", None),
            ("a.ts", 'Prisma.raw("a $b")', None),
            ("a.ts", "sql.raw(`a ${x}", sql),
            ("a.js", "function execSync(command) {", None),
            ("a.py", "def passthru(command):", None),
            # The statement is run on another line.
            ("a.py", 'query = f"SELECT * FROM t WHERE id = {key}"', sql),
            ("a.py", 'query = "SELECT * FROM t WHERE id = %s" % key', sql),
            ("a.py", 'return "DELETE FROM t WHERE id = {}".format(key)', sql),
            ("a.js", "const text = `UPDATE t SET a = 1 WHERE id = ${id}`;", sql),
            ("a.js", "let text = 'INSERT INTO t VALUES (' + id;", sql),
            ("a.go", 'q := fmt.Sprintf("SELECT * FROM t WHERE id = %s", id)', sql),
            ("a.java", 'String q = "SELECT * FROM t WHERE id = " + id;', sql),
            ("a.php", '$q = "SELECT * FROM t WHERE id = $id";', sql),
            ("a.java", 'String q = "SELECT * FROM t " +', None),
            ("a.java", 'String q = "SELECT * FROM t" + " WHERE id = ?";', None),
            ("a.py", 'q = "SELECT * FROM t" + f" WHERE id = {key}"', sql),
            ("a.py", 'query = "SELECT * FROM t WHERE id = %s"', None),
            ("a.py", 'query = f"SELECT * FROM t"', None),
            ("a.js", "const text = 'SELECT * FROM t WHERE id = $1';", None),
            ("a.js", 'const text = "SELECT * FROM t WHERE id = $id";', None),
            ("a.ts", "const rows = await sql`SELECT * FROM t WHERE id = ${id}`;", None),
            ("a.ts", "const query = Prisma.sql`DELETE FROM t WHERE id = ${id}`;", None),
            ("a.py", 'label = f"Select a file from {folder}"', None),
            ("a.js", "label = `Update ${name}`;", None),
            ("a.py", 'self.prepare_message("Create table " + name)', None),
            ("a.py", 'api.query_action(f"update {x}")', None),
            ("a.py", """cur.execute(f"SELECT '{{}}'")""", None),
            ("a.py", 'cur.execute(f"SELECT a FROM t WHERE " f"id={x}")', sql),
            ("a.py", 'cur.execute("SELECT a FROM t WHERE " f"id={x}")', sql),
            ("a.py", 'cur.execute(f"SELECT a FROM t WHERE " + x)', sql),
            ("a.py", 'cur.execute(query="SELECT a FROM t WHERE " + x)', sql),
            ("a.py", "cur.execute('''SELECT a FROM t WHERE id = %s''' % x)", sql),
            ("a.py", 'cur.executemany("INSERT INTO " + table + " VALUES (?)", rows)', sql),
            ("a.py", 'cur.execute("ALTER TABLE " + table)', sql),
            ("a.py", 'cur.execute("CREATE UNIQUE INDEX " + name)', sql),
            ("a.py", 'cur.execute("REPLACE INTO " + table)', sql),
            ("a.py", 'cur.execute("TRUNCATE TABLE " + table)', sql),
            ("a.go", 'db.Exec("DELETE FROM t WHERE id = " + id)', sql),
            ("a.go", 'db.QueryRowContext(r.Context(), "SELECT a FROM t WHERE id = "+id)', sql),
            ("a.php", '$pdo->exec("DELETE FROM t WHERE id = $id");', sql),
            ("a.php", '$pdo->prepare("SELECT a FROM $table");', sql),
            ("a.js", r"""el.innerHTML = "<a href=\"x\">y</a>";""", None),
            ("a.js", r"el.innerHTML = 'it\'s';", None),
            ("a.js", r"el.innerHTML = 'it\'s ' + name;", html),
            ("a.js", 'el.innerHTML = "US$5";', None),
            ("a.js", "el.innerHTML = '' /* cleared */;", None),
            ("a.js", "el.innerHTML = '' /* a */ + name;", html),
            ("a.js", "set([el.innerHTML = ''], 1)", None),
            ("a.js", "f(el.innerHTML = '', 1)", None),
            ("a.py", 'x = mark_safe("""<b>x</b>""")', None),
            ("a.py", "x = mark_safe('''<b>x</b>''')", None),
            ("a.py", "def mark_safe(text):", None),
            ("a.py", "os.system(r'clear')", None),
            ("a.py", 'os.system("""clear""")', None),
            ("a.rb", "Kernel::eval(text)", run),
            ("a.php", "public function &exec($sql)", None),
            ("a.js", "async function* exec(sql) {", None),
            ("a.js", "opts.rejectUnauthorized = false;", tls),
            ("a.json5", "'rejectUnauthorized': false,", tls),
            ("a.go", "\t\tInsecureSkipVerify:       true,", tls),
            ("a.php", "CURLOPT_SSL_VERIFYHOST    => 0,", tls),
            ("a.php", "curl_setopt($ch, CURLOPT_SSL_VERIFYPEER, FALSE);", tls),
            ("a.rs", ".danger_accept_invalid_hostnames(true)", tls),
            ("a.py", "data = dill.loads(raw)", load),
            ("a.rb", "data = YAML.unsafe_load(text)", load),
            ("a.py", "data = yaml.load(text, Loader = UnsafeLoader)", load),
            ("a.php", "public function unserialize($data)", None),
            ("a.php", "$x = $this->serializer->unserialize($data);", None),
            ("a.js", "node.outerHTML = name", html),
            ("a.js", 'node.innerHTML = "<b>fixed</b>"', None),
            ("a.js", "node.innerHTML = `<b>fixed</b>`;", None),
            ("a.js", "node.innerHTML = '<b>' + name;", html),
            ("a.js", "list.forEach(el => { el.innerHTML = '' })", None),
            ("a.js", "list.forEach((el) => (el.innerHTML = ''));", None),
            ("a.js", "el.innerHTML = '' // clear", None),
            ("a.js", "document.write(text);", html),
            ("a.js", "document.writeln('<p>' + text);", html),
            ("a.js", "document.write('<p>hi</p>');", None),
            ("a.js", "node.insertAdjacentHTML('beforeend', '<br>');", None),
            ("a.py", 'return mark_safe("<b>x</b>")', None),
            ("a.py", "pipe = os.popen(f'ls {name}')", shell),
            ("a.py", 'os.system("clear")', None),
            ("a.php", "passthru($command);", shell),
            ("a.php", 'shell_exec("ls $name");', shell),
            ("a.js", "execSync('git log ' + ref)", shell),
            ("a.js", """execSync("git log " + ref, { encoding: 'utf8' })""", shell),
            ("a.js", "execSync(`git status`)", None),
            ("a.js", "const out = execSync(", None),
            ("a.py", 'cur.execute("""SELECT * FROM t WHERE id = %s""" % key)', sql),
            ("a.py", 'cur.execute(f"SELECT 1", {"a": 1})', None),
            ("a.py", "cur.execute(rf'delete from t where id = {key}')", sql),
            ("a.py", "session.execute('WITH a AS (SELECT 1) SELECT ' + name)", sql),
            ("a.ts", "db.query<User>(`update t set a = ${a}`);", sql),
            ("a.ts", "knex.raw(`insert into t values (${a})`);", sql),
            ("a.ts", "prisma.$executeRawUnsafe(text);", sql),
            ("a.ts", 'db.query("select * from t where id = $id", { $id: 1 });', None),
            ("a.go", 'rows, err := db.QueryContext(ctx, "SELECT * FROM t WHERE id = " + id)', sql),
            ("a.go", 'rows, err := db.Query(fmt.Sprintf("SELECT * FROM t WHERE id = %s", id))', sql),
            ("a.go", 'rows, err := db.Query("SELECT * FROM t WHERE id = $1", id)', None),
            ("a.java", 'con.prepareStatement("DROP TABLE " + name);', sql),
            ("a.php", '$pdo->query("SELECT * FROM t WHERE id = $id");', sql),
            ("a.php", "$pdo->query('SELECT * FROM t WHERE id = ' . $id);", sql),
            ("a.php", "$pdo->exec('SET NAMES utf8');", None),
            ("a.php", '$pdo->exec("CREATE TABLE t (id int)");', None),
            ("a.php", "$redis->eval($script, 1, 'k');", None),
            ("a.php", "Lua::eval($script);", None),
            ("a.php", "public function exec($sql)", None),
            ("a.rb", 'db.execute("SELECT * FROM t WHERE id = #{id}")', sql),
            ("a.rb", "def exec(*args)", None),
            ("a.rb", "eval(text)", run),
            ("a.js", "run = a ? b:eval(c)", run),
            *((f"a.{ext}", "eval(text)", run) for ext in ("cjs", "mts", "cts", "vue", "svelte", "tsx")),
            ("a.py", "# eval(text)", None),
            ("a.js", "// node.innerHTML = name;", None),
            ("a.py", "# os.system(command)", None),
            ("a.test.js", "node.innerHTML = name;", None),
            ("a.md", "node.innerHTML = name;", None))
        root = self._repo()
        for number, (name, line, _) in enumerate(cases):
            write(root / str(number) / name, line + "\n")
        found = rp.run("HEAD", root=root)[0]["security_hazards"]
        for number, (name, line, kind) in enumerate(cases):
            with self.subTest(name=name, line=line):
                self.assertEqual([lead["kind"] for lead in found if lead["file"] == f"{number}/{name}"], [kind] if kind else [])

    def test_more_libraries_and_answers_to_other_sites_are_leads(self):
        sql, shell, cors, temp = "SQL built from strings", "shell command from a string", "any site allowed to read answers", "temporary file name another program can take"
        cases = (
            ("a.py", """rows = session.execute(text(f"SELECT * FROM t WHERE n = '{name}'"))""", sql),
            ("a.py", """rows = session.execute(sa.text("DELETE FROM t WHERE n = '%s'" % name))""", sql),
            ("a.py", """rows = session.execute(text("SELECT * FROM t WHERE n = :name"), {"name": name})""", None),
            ("a.py", 'label.text(f"Select {count} files from {folder}")', None),
            ("a.py", 'title = text(f"Update {name} now")', None),
            ("A.cs", """var c = new SqlCommand("SELECT * FROM t WHERE n = '" + name + "'", conn);""", sql),
            ("A.cs", """using var c = new NpgsqlCommand($"SELECT * FROM t WHERE n = '{name}'", conn);""", sql),
            ("A.cs", """cmd.CommandText = $"DELETE FROM t WHERE n = '{name}'";""", sql),
            ("A.cs", """ctx.Users.FromSqlRaw($"SELECT * FROM t WHERE n = '{name}'");""", sql),
            ("A.cs", """await ctx.Database.ExecuteSqlRawAsync($@"UPDATE t SET n = '{name}'");""", sql),
            ("A.cs", """conn.Query<User>($"SELECT * FROM t WHERE n = '{name}'");""", sql),
            ("A.cs", """await conn.QueryFirstOrDefaultAsync<User>("SELECT * FROM t WHERE n = '" + name + "'");""", sql),
            ("A.cs", """ctx.Users.FromSqlInterpolated($"SELECT * FROM t WHERE n = {name}");""", None),
            ("A.cs", """ctx.Users.FromSqlRaw("SELECT * FROM t WHERE n = {0}", name);""", None),
            ("A.cs", """new SqlCommand("SELECT * FROM t WHERE n = @name", conn);""", None),
            ("A.cs", """new SqlCommand("SELECT a, b " + "FROM t", conn);""", None),
            ("A.cs", """new SqlCommand("SELECT a, b " + @"FROM t", conn);""", None),
            ("A.java", """em.createQuery("SELECT u FROM User u WHERE u.name = '" + n + "'");""", sql),
            ("A.java", """em.createNativeQuery("SELECT * FROM t WHERE n = '" + n + "'", User.class);""", sql),
            ("A.java", """session.createQuery("from User u where u.name = '" + n + "'");""", sql),
            ("A.java", """em.createQuery("SELECT u FROM User u WHERE u.name = :n").setParameter("n", n);""", None),
            ("A.java", """jdbc.queryForObject("SELECT * FROM t WHERE n = '" + n + "'", mapper);""", sql),
            ("A.kt", """st.executeQuery("SELECT * FROM t WHERE n = '$name'")""", sql),
            ("A.kt", """db.rawQuery("SELECT * FROM t WHERE n = '${user.name}'", null)""", sql),
            ("A.kt", """db.execSQL("DELETE FROM t WHERE n = '" + name + "'")""", sql),
            ("A.kt", """db.rawQuery("SELECT * FROM t WHERE n = ?", arrayOf(name))""", None),
            ("a.rb", """User.find_by_sql("SELECT * FROM t WHERE n = '#{name}'")""", sql),
            ("a.rb", """connection.exec_query("SELECT * FROM t WHERE n = '#{name}'")""", sql),
            ("a.rb", """User.find_by_sql(["SELECT * FROM t WHERE n = ?", name])""", None),
            ("a.php", """$r = mysqli_query($db, "SELECT * FROM t WHERE n = '$name'");""", sql),
            ("a.php", """$r = pg_query($db, "SELECT * FROM t WHERE n = " . $name);""", sql),
            ("a.php", """$r = DB::select("SELECT * FROM t WHERE n = '$name'");""", sql),
            ("a.php", """$r = DB::select("SELECT * FROM t WHERE n = ?", [$name]);""", None),
            ("a.php", """$r = pg_query_params($db, "SELECT * FROM t WHERE n = $1", [$name]);""", None),
            # What an annotation is given is fixed when the program is built.
            ("A.java", '@Query("select u from #{#entityName} u where u.lastname = ?1")', None),
            ("A.java", '@Query("SELECT u FROM User u WHERE u.id = ?#{principal.id}")', None),
            ("A.java", """@Query("SELECT * FROM " + PREFIX + name + " WHERE id = :id")""", None),
            ("A.kt", '@Query("SELECT * FROM ${Tables.USERS} WHERE id = :id")', None),
            # A name in capitals is a constant.
            ("A.java", 'db.execSQL("DROP TABLE IF EXISTS " + TABLE_NAME);', None),
            ("A.java", 'db.execSQL("DROP TABLE IF EXISTS " + UserEntry.TABLE_NAME);', None),
            ("A.kt", 'db.execSQL("DROP TABLE IF EXISTS ${UserEntry.TABLE_NAME}")', None),
            ("A.java", 'db.execSQL("CREATE TABLE " + TABLE + " (id INTEGER)");', None),
            ("A.java", 'db.rawQuery("SELECT * FROM " + TABLE_NAME + " WHERE id = ?", args);', None),
            ("A.java", """db.rawQuery("SELECT * FROM " + TABLE_NAME + " WHERE n = '" + name + "'", null);""", sql),
            ("A.java", """em.createQuery("SELECT u " + "FROM User u WHERE n = '" + n + "'");""", sql),
            ("A.java", 'db.execSQL("DROP TABLE " + TABLES[index]);', sql),
            ("A.cs", 'conn.Query<User>($"SELECT * FROM {nameof(User)} WHERE Id = @id", new { id });', None),
            ("A.cs", """conn.Query<User>($"SELECT * FROM {nameof(User)} WHERE n = '{name}'");""", sql),
            ("A.cs", """conn.Query<User>($"SELECT '{{}}' FROM t WHERE n = @n", new { n });""", None),
            ("A.cs", """var c = new SQLiteCommand("SELECT * FROM t WHERE n = '" + name + "'", conn);""", sql),
            ("A.kt", """db.rawQuery("SELECT * FROM t WHERE n LIKE '%$name%'", null)""", sql),
            ("a.php", """$r = mysqli_query($db, "SELECT * FROM t WHERE n LIKE '%$name%'");""", sql),
            ("a.php", """$r = pg_query($db, "SELECT * FROM t WHERE n LIKE '%{$name}%'");""", sql),
            ("a.php", """$r = pg_query($db, "SELECT '$1' FROM t");""", None),
            ("a.py", """rows = session.execute(text(f"SELECT '{{}}' FROM t"))""", None),
            ("a.py", """rows = session.execute(text("SELECT a " + "FROM t"))""", None),
            ("a.py", """rows = session.execute(text("SELECT a FROM " + "t"))""", None),
            ("A.java", 'response.setHeader("Access-Control-Allow-Origin", request.getHeader("Origin"));', cors),
            ("a.js", "res.setHeader('Access-Control-Allow-Origin', '*'); log(req.headers.origin);", None),
            ("A.java", 'Runtime.getRuntime().exec("convert " + name);', shell),
            ("A.java", 'Process p = Runtime.getRuntime().exec(String.format("convert %s", name));', shell),
            ("A.kt", 'Runtime.getRuntime().exec("convert $name")', shell),
            ("A.java", 'Runtime.getRuntime().exec("uptime");', None),
            ("A.java", 'Runtime.getRuntime().exec(new String[] {"convert", name});', None),
            ("a.py", "path = tempfile.mktemp()", temp),
            ("a.py", "handle, path = tempfile.mkstemp()", None),
            ("a.js", "res.setHeader('Access-Control-Allow-Origin', req.headers.origin);", cors),
            ("a.js", "res.header('Access-Control-Allow-Origin', req.get('origin'));", cors),
            ("a.js", "'Access-Control-Allow-Origin': request.headers.get('Origin') || '*',", cors),
            ("a.js", "app.use(cors({ origin: true, credentials: true }));", cors),
            ("a.go", 'w.Header().Set("Access-Control-Allow-Origin", r.Header.Get("Origin"))', cors),
            ("a.php", "header('Access-Control-Allow-Origin: ' . $_SERVER['HTTP_ORIGIN']);", cors),
            ("a.php", 'header("Access-Control-Allow-Origin: {$_SERVER[\'HTTP_ORIGIN\']}");', cors),
            ("a.py", 'response["Access-Control-Allow-Origin"] = request.headers["Origin"]', cors),
            ("site.conf", "add_header Access-Control-Allow-Origin $http_origin always;", cors),
            ("a.js", "res.setHeader('Access-Control-Allow-Origin', 'https://app.example.com');", None),
            ("a.js", "res.setHeader('Access-Control-Allow-Origin', '*');", None),
            ("a.js", "app.use(cors({ origin: true }));", None),
            ("a.js", "app.use(cors({ origin: allowed, credentials: true }));", None))
        root = self._repo()
        for number, (name, line, _) in enumerate(cases):
            write(root / str(number) / name, line + "\n")
        found = rp.run("HEAD", root=root)[0]["security_hazards"]
        for number, (name, line, kind) in enumerate(cases):
            with self.subTest(name=name, line=line):
                self.assertEqual([lead["kind"] for lead in found if lead["file"] == f"{number}/{name}"], [kind] if kind else [])

    def test_a_table_name_in_capitals_does_not_take_the_place_of_a_lead(self):
        """A file shows one lead of each kind, its first."""
        root = self._repo()
        built = """st.executeQuery("SELECT * FROM t WHERE n = '" + n + "'");"""
        for name, line in (("Db.java", 'db.execSQL("DROP TABLE IF EXISTS " + TABLE_NAME);'), ("Repo.java", '@Query("select u from #{#entityName} u")')):
            write(root / name, f"{line}\n{built}\n")
        self.assertEqual([(lead["file"], lead["snippet"]) for lead in rp.run("HEAD", root=root)[0]["security_hazards"]], [("Db.java", built), ("Repo.java", built)])

    def test_a_weakened_sign_in_is_a_lead(self):
        token, csrf, page, guess, weak = (
            "token accepted without a check", "cross-site request check turned off", "template built from text",
            "secret from a guessable random", "password hashed with MD5 or SHA-1")
        cases = (
            ("a.py", 'jwt.decode(raw, key, options={"verify_signature": False})', token),
            ("a.py", "options = dict(verify_signature=False)", token),
            ("a.py", 'options["verify_exp"] = False', token),
            ("a.py", 'jwt.decode(raw, key, algorithms=["HS256", "none"])', token),
            ("a.js", "jwt.verify(raw, key, { algorithms: ['none'] })", token),
            ("a.js", "jwt.sign(data, '', { algorithm: 'none' })", token),
            ("a.js", 'const header = { alg: "none", typ: "JWT" };', token),
            ("a.js", "jwt.verify(raw, key, { ignoreExpiration: true })", token),
            ("a.rb", "JWT.decode raw, nil, false", token),
            ("a.rb", "JWT.decode(raw, nil, false)", token),
            ("a.go", "parsed, _, err := parser.ParseUnverified(raw, claims)", token),
            ("a.go", "return jwt.UnsafeAllowNoneSignatureType, nil", token),
            ("a.cs", "RequireSignedTokens = false,", token),
            ("a.cs", "ValidateLifetime = false", token),
            ("a.py", 'jwt.decode(raw, key, options={"verify_signature": True})', None),
            ("a.py", 'if header["alg"] == "none":', None),
            ("a.js", "if (header.alg === 'none') throw new Error();", None),
            ("a.js", "jwt.verify(raw, key, { algorithms: ['HS256'] })", None),
            ("a.py", 'jwt.encode(data, None, algorithm="none")', token),
            ("a.js", "animate({ algorithm: 'none' })", None),
            ("a.js", "jwt.verify(raw, key, { ignoreExpiration: false })", None),
            ("a.go", "func (p *Parser) ParseUnverified(raw string) error {", None),
            ("a.rb", "JWT.decode(raw, key, true, { algorithm: 'HS256' })", None),
            ("a.py", "@csrf_exempt", csrf),
            ("a.py", "path('hook/', csrf_exempt(hook)),", csrf),
            ("a.py", "WTF_CSRF_ENABLED = False", csrf),
            ("a.java", "http.csrf().disable()", csrf),
            ("a.java", "http.csrf(csrf -> csrf.disable())", csrf),
            ("a.java", ".csrf(AbstractHttpConfigurer::disable)", csrf),
            ("a.java", "http.csrf(c -> c.disable())", csrf),
            ("a.java", "http.csrf(CsrfConfigurer::disable)", csrf),
            ("a.py", "csrf.exempt(hook)", csrf),
            ("a.py", "@csrf.exempt", csrf),
            ("a.py", '@method_decorator(csrf_exempt, name="dispatch")', csrf),
            ("a.rb", "config.action_controller.allow_forgery_protection = false", csrf),
            ("a.cs", "[HttpPost, IgnoreAntiforgeryToken]", csrf),
            ("a.kt", "http { csrf { disable() } }", csrf),
            ("a.rb", "skip_before_action :verify_authenticity_token, only: :hook", csrf),
            ("a.rb", "skip_forgery_protection", csrf),
            ("a.cs", "[IgnoreAntiforgeryToken]", csrf),
            ("a.py", "from django.views.decorators.csrf import csrf_exempt", None),
            ("a.py", "WTF_CSRF_ENABLED = True", None),
            ("a.java", "http.csrf(Customizer.withDefaults())", None),
            ("a.rb", "before_action :verify_authenticity_token", None),
            ("a.py", "return render_template_string(text)", page),
            ("a.py", 'return render_template_string(f"<p>{name}</p>")', page),
            ("a.py", 'return render_template_string("<p>" + name)', page),
            ("a.py", 'return Template(f"Hi {name}").render()', page),
            ("a.py", 'return render_template_string("<p>{{ name }}</p>", name=name)', None),
            ("a.py", "return render_template_string(PAGE, name=name)", None),
            ("a.py", 'return render_template_string("""', None),
            ("a.py", "return render_template_string(", None),
            ("a.py", "from flask import render_template_string", None),
            ("a.py", "def render_template_string(source, **context):", None),
            ("a.py", 'return Template("Hi $name").substitute(name=name)', None),
            ("a.js", "const token = Math.random().toString(36).slice(2);", guess),
            ("a.ts", "const resetToken: string = Math.random().toString(36);", guess),
            ("a.js", "user.password = 'x' + Math.random();", guess),
            ("a.js", "{ apiKey: Math.random().toString(36) }", guess),
            ("a.py", "otp = random.randint(100000, 999999)", guess),
            ("a.py", 'session["reset_token"] = "".join(random.choices(string.ascii_letters, k=20))', guess),
            ("a.py", 'password = "".join(random.choice(chars) for _ in range(12))', guess),
            ("a.go", 'token := fmt.Sprintf("%d", rand.Intn(1000000))', guess),
            ("a.php", "$token = md5(uniqid());", guess),
            ("a.php", "$otp = rand(1000, 9999);", guess),
            ("a.js", "const key = Math.random();", None),
            ("a.js", "const tokenCount = Math.random() * 10;", None),
            ("a.py", "secret_number = random.randint(1, 100)", None),
            ("a.py", "tokens = random.sample(tokens, 5)", None),
            ("a.py", "token = random.choice(vocab)", None),
            ("a.py", "token = secrets.token_urlsafe()", None),
            ("a.py", "token = secrets.SystemRandom().randint(1, 9)", None),
            ("a.rb", "token = SecureRandom.hex", None),
            ("a.js", "const [token, setToken] = useState(() => Math.random());", guess),
            ("a.py", "if not csrf_token: time.sleep(random.random())", None),
            ("a.js", "const id = own ? token : Math.random();", None),
            ("a.py", 'headers = {"X-Token": token, "X-Trace": random.randint(1, 9)}', None),
            ("a.py", 'login(password="x"); time.sleep(random.random())', None),
            ("a.py", 'mask_token = "[MASK]" if random.random() < 0.8 else word', None),
            ("a.py", 'next_token = random.choice(["a", "b"])', None),
            ("a.js", "password += chars.charAt(Math.floor(Math.random() * chars.length));", guess),
            ("a.php", "$password .= $chars[rand(0, 61)];", guess),
            ("a.js", "const makeToken = () => Math.random();", guess),
            ("a.py", "self.session_id = random.getrandbits(64)", guess),
            ("a.py", "nonce = random.random()", guess),
            ("a.php", "$passwd = mt_rand();", guess),
            ("a.jsx", "<TokenRow token={token} key={Math.random()} />", None),
            ("a.jsx", '<Field label="Password:" key={Math.random()} />', None),
            ("a.js", "fetch(`/api?token=${token}&r=${Math.random()}`);", None),
            ("a.js", "img.src = '/captcha?token=' + token + '&_=' + Math.random();", None),
            ("a.ts", "const f = (token: string) => Math.random();", None),
            ("a.ts", "function f(token: string) { return Math.random(); }", None),
            ("a.ts", "tokens.map(token => Math.random());", None),
            ("a.js", "hotpink = Math.random();", None),
            ("a.js", "if (token === cache) delay = Math.random();", None),
            ("a.py", "digest = hashlib.md5(password.encode()).hexdigest()", weak),
            ("a.py", 'digest = hashlib.new("sha1", password)', weak),
            ("a.php", "if (md5($_POST['password']) === $row['hash']) {", weak),
            ("a.js", "crypto.createHash('md5').update(user.password).digest('hex')", weak),
            ("a.rb", "Digest::SHA1.hexdigest(password)", weak),
            ("a.py", "digest = hashlib.md5(body).hexdigest()", None),
            ("a.py", "def md5(password):", None),
            ("a.rb", "Digest::MD5.hexdigest(password)", weak),
            ("a.java", "String h = md5(user.password);", weak),
            ("a.java", "public static String md5(String password) {", None),
            ("a.java", "String md5(String salt, String password) {", None),
            ("a.cs", "static string Sha1(string password) {", None),
            ("a.ts", "md5(password: string): string {", None),
            ("a.kt", "fun md5(password: String): String {", None),
            ("a.go", "func (h Hasher) md5(password string) string {", None),
            ("a.rb", "def self.md5(password)", None),
            ("a.py", "bcrypt.hashpw(password, salt)", None),
            ("a.js", "etag = md5(body); check(password);", None),
            ("a.py", "# hashlib.md5(password)", None),
            ("a.java", "String token = String.valueOf(new Random().nextInt(999999));", guess),
            ("a.java", "int otp = ThreadLocalRandom.current().nextInt(100000, 999999);", guess),
            ("a.cs", "var otp = new Random().Next(1000, 9999);", guess),
            ("a.cs", "string resetToken = Random.Shared.Next().ToString();", guess),
            ("a.kt", "val otp = Random.nextInt(1000, 9999)", guess),
            ("a.java", 'String otp = String.format("%06d", new Random().nextInt(999999));', guess),
            ("a.java", "String token = Long.toHexString(new Random(seed).nextLong());", guess),
            ("a.java", "int otp = random.nextInt(9999);", None),
            ("a.rb", "otp = SecureRandom.rand(9999)", None),
            ("a.go", "otp := rand.Int32N(9999)", guess),
            ("a.go", "token := rand.Int64N(max)", guess),
            ("a.rb", "h = { 'token' => Random.rand(9999) }", guess),
            ("a.cs", "tokens.OrderBy(token => Random.Shared.Next()).ToList();", None),
            ("a.cs", "var kept = tokens.OrderBy(token => new Random().Next());", None),
            ("a.kt", "fun sample(sessionId: String) = Random.nextDouble() < RATE", None),
            ("a.kt", "fun backoff(token: String): Long = Random.nextLong(100L)", None),
            ("a.kt", "fun bucket(token: String?): Int { return Random.nextInt(10) }", None),
            ("a.java", "for (String token : tokens) counts[new Random().nextInt(4)]++;", None),
            ("a.dart", "md5.convert(utf8.encode(password)).toString()", weak),
            ("a.cs", "MD5.Create().ComputeHash(Encoding.UTF8.GetBytes(password))", weak),
            ("a.cs", "new SHA1CryptoServiceProvider().ComputeHash(Encoding.UTF8.GetBytes(password))", weak),
            ("a.cs", "sha1.ComputeHash(Encoding.UTF8.GetBytes(password))", weak),
            ("a.java", "DigestUtils.shaHex(password)", weak),
            ("a.cs", "SHA256.Create().ComputeHash(Encoding.UTF8.GetBytes(password))", None),
            ("a.py", "self.hash('md5', password)", None),
            ("a.php", "$this->hash('md5', $password)", None),
            ("a.php", "hash_hmac('sha1', $password, $key)", None),
            ("a.dart", "final otp = Random().nextInt(9999);", guess),
            ("a.rb", "otp = Random.rand(9999)", guess),
            ("a.go", "otp := rand.IntN(9999)", guess),
            ("a.php", "$user = ['token' => rand(1, 9)];", guess),
            ("a.js", "const token = a && Math.random();", guess),
            ("a.js", "token ||= Math.random().toString(36);", guess),
            ("a.js", "this.token ??= Math.random();", guess),
            ("a.java", "String token = String.valueOf(new SecureRandom().nextInt(999999));", None),
            ("a.dart", "final otp = Random.secure().nextInt(9999);", None),
            ("a.cs", "var otp = RandomNumberGenerator.GetInt32(1000, 9999);", None),
            ("a.go", "otp, err := rand.Int(rand.Reader, max)", None),
            ("a.java", "int delay = new Random().nextInt(100);", None),
            ("a.java", "if (token == null) wait(new Random().nextInt(100));", None),
            ("a.java", "return DigestUtils.md5Hex(password);", weak),
            ("a.java", "DigestUtils.sha1Hex(salt + password)", weak),
            ("a.java", "DigestUtils.md5DigestAsHex(password.getBytes())", weak),
            ("a.java", "Hashing.md5().hashString(password, UTF_8)", weak),
            ("a.go", "sum := md5.Sum([]byte(password))", weak),
            ("a.go", "sum := sha1.Sum([]byte(user.Password))", weak),
            ("a.cs", "var hash = MD5.HashData(Encoding.UTF8.GetBytes(password));", weak),
            ("a.cs", "var hash = md5.ComputeHash(Encoding.UTF8.GetBytes(password));", weak),
            ("a.php", "$hash = hash('md5', $password);", weak),
            ("a.js", "crypto.hash('sha1', password)", weak),
            ("a.js", "CryptoJS.MD5(password).toString()", weak),
            ("a.ts", "md5(password?: string) {", None),
            ("a.java", "return DigestUtils.md5Hex(file);", None),
            ("a.java", "return DigestUtils.sha256Hex(password);", None),
            ("a.go", "sum := sha256.Sum256([]byte(password))", None),
            ("a.php", "$hash = hash('sha256', $password);", None),
            ("a.php", "$hash = password_hash($password, PASSWORD_DEFAULT);", None))
        root = self._repo()
        for number, (name, line, _) in enumerate(cases):
            write(root / str(number) / name, line + "\n")
        model, problems, code = rp.run("HEAD", root=root)
        self.assertEqual((problems, code), ([], 0))
        for number, (name, line, kind) in enumerate(cases):
            with self.subTest(name=name, line=line):
                self.assertEqual([lead["kind"] for lead in model["security_hazards"] if lead["file"] == f"{number}/{name}"], [kind] if kind else [])

    def test_a_value_of_the_request_that_picks_a_place_is_a_lead(self):
        go, fetch, path = "redirect to an address from the request", "address from the request is fetched", "file path from the request"
        cases = (
            ("a.js", "res.redirect(req.query.next);", go),
            ("a.js", "return res.redirect(302, req.query.next || '/');", go),
            ("a.js", "res.redirect(`${req.body.url}`);", go),
            ("a.js", "res.redirect(decodeURIComponent(req.query.next));", go),
            ("a.ts", "return NextResponse.redirect(new URL(searchParams.get('to')!));", go),
            ("a.ts", "return c.redirect(c.req.query('to'));", go),
            ("a.js", "ctx.redirect(ctx.query.to);", go),
            ("a.py", 'return redirect(request.args.get("next") or "/")', go),
            ("a.py", 'return HttpResponseRedirect(request.GET["next"])', go),
            ("a.py", 'return RedirectResponse(url=request.query_params["next"])', go),
            ("a.rb", "redirect_to params[:url]", go),
            ("a.rb", "redirect_to(params[:url], allow_other_host: true)", go),
            ("a.php", "header('Location: ' . $_GET['url']);", go),
            ("a.php", 'header("Location: $_GET[url]");', go),
            ("a.php", "return redirect($request->input('to'));", go),
            ("a.java", 'response.sendRedirect(request.getParameter("to"));', go),
            ("a.go", 'http.Redirect(w, r, r.URL.Query().Get("to"), http.StatusFound)', go),
            ("a.cs", 'return Redirect(Request.Query["to"]);', go),
            ("a.js", "res.redirect('/login?next=' + req.query.next);", None),
            ("a.js", "res.redirect(`/users/${req.params.id}`);", None),
            ("a.js", "res.redirect('https://' + req.headers.host + req.url);", None),
            ("a.js", "res.redirect(safe(req.query.next));", None),
            ("a.py", 'return redirect(url_for("a", page=request.args["page"]))', None),
            ("a.py", "return redirect(request.path)", None),
            ("a.rb", "redirect_to user_path(params[:id])", None),
            ("a.js", "// res.redirect(req.query.next);", None),
            ("a.py", 'return redirect(view, request.GET["id"])', None),
            ("a.py", 'with open(params["path"]) as f:', None),
            ("a.js", "const r = await fetch(req.query.url);", fetch),
            ("a.js", "axios.get(req.body.url)", fetch),
            ("a.py", 'requests.get(request.args["url"], timeout=5)', fetch),
            ("a.py", 'urllib.request.urlopen(request.form["url"])', fetch),
            ("a.php", "$page = file_get_contents($_GET['url']);", fetch),
            ("a.go", 'resp, err := http.Get(r.FormValue("url"))', fetch),
            ("a.rb", "Net::HTTP.get(URI(params[:url]))", fetch),
            ("a.py", "requests.get(URL, params=request.args)", None),
            ("a.js", "fetch(`https://api.example.com/${req.params.id}`)", None),
            ("a.js", "axios.post(URL, req.body)", None),
            ("a.js", "res.sendFile(path.join(DIR, req.params.name));", path),
            ("a.js", "fs.readFile('./files/' + req.query.name, done);", path),
            ("a.js", "const s = fs.createReadStream(`up/${req.params.id}`);", path),
            ("a.js", "res.download(req.query.file);", path),
            ("a.py", 'with open(os.path.join(DIR, request.args["f"])) as f:', path),
            ("a.py", 'return send_file(request.args["f"])', path),
            ("a.php", "include $_GET['page'];", path),
            ("a.php", "require_once('pages/' . $_GET['page'] . '.php');", path),
            ("a.php", "readfile($dir . $_GET['f']);", path),
            ("a.rb", "send_file Rails.root.join(params[:f])", path),
            ("a.rb", "File.read(params[:f])", path),
            ("a.go", 'data, err := os.ReadFile(r.URL.Query().Get("f"))', path),
            ("a.js", "res.sendFile(req.params.name, { root: DIR });", None),
            ("a.js", "fs.readFile(path.join(DIR, path.basename(req.params.name)), done);", None),
            ("a.py", 'open(os.path.join(DIR, secure_filename(request.files["f"].filename)), "wb")', None),
            ("a.py", 'open(PATH, "w").write(request.data)', None),
            ("a.py", 'Image.open(request.files["f"])', None),
            ("a.js", "fs.writeFile(FILE, req.body, done);", None),
            ("a.js", "const name = req.query.name;", None),
            ("a.ts", "return NextResponse.redirect(request.nextUrl.searchParams.get('next')!);", go),
            ("a.java", 'resp.sendRedirect(req.getParameter("url"));', go),
            ("a.go", 'c.Redirect(http.StatusFound, c.Query("url"))', go),
            ("a.go", 'http.Redirect(w, req, req.URL.Query().Get("to"), 302)', go),
            ("a.py", "return redirect(self.request.GET.get('next'))", go),
            ("a.cs", 'context.Response.Redirect(context.Request.Query["url"]);', go),
            ("a.py", 'return redirect(unquote(request.values["next"]))', go),
            ("a.php", "header('location: ' . $_COOKIE['to']);", go),
            ("a.js", "const r = await window.fetch(req.query.url);", fetch),
            ("a.js", "const r = await got(req.query.url);", fetch),
            ("a.py", 'httpx.get(request.query_params["url"])', fetch),
            ("a.go", 'data, _ := os.Open(filepath.Join(root, r.FormValue("f")))', path),
            ("a.py", 'open(os.path.join(root, request.args["f"]))', path),
            ("a.js", "fs.readFile(path.join(root, req.params.name), done);", path),
            ("a.rb", 'send_file "#{Rails.root}/files/#{params[:f]}"', path),
            ("a.js", "fs.unlinkSync(DIR + req.body.name);", path),
            ("a.py", 'return FileResponse(DIR / request.path_params["f"])', path),
            ("a.cs", 'var s = File.ReadAllText(Path.Combine(dir, Request.Query["f"]));', path),
            ("a.js", "const include = `x`; require(`./plugins/${req.params.name}`);", path),
            ("a.js", "fs.readFile(`${root}/${req.params.name}`, done);", path),
            ("a.py", """open(f"{root}/{request.args['f']}")""", path),
            ("a.js", "fs.readFile(path.join(process.cwd(), 'up', req.params.name), done);", path),
            ("a.py", 'open(os.path.join(os.getcwd(), request.args["f"]))', path),
            ("a.php", "include $request->input('page');", path),
            ("a.js", "res.download(req.query.f, 'x.pdf');", path),
            ("a.js", "res.download(path.join(DIR, req.params.f), 'x');", path),
            ("a.rb", "File.open(params[:user][:avatar].original_filename)", path),
            ("a.js", "fs.readFile(dir + name + req.params.x, done);", path),
            ("a.js", "globalThis.fetch(req.query.url);", fetch),
            ("a.php", """header("Location: {$_GET['url']}");""", go),
            ("a.php", 'header("Location: " . $request->input("to"), true, 302);', go),
            ("a.php", "return redirect()->to($request->input('to'));", go),
            ("a.php", "return redirect()->away($request->query('to'));", go),
            ("a.php", "return Redirect::to($request->input('to'));", go),
            ("a.rb", 'redirect_to "#{params[:url]}"', go),
            ("a.py", "return HttpResponsePermanentRedirect(request.GET['next'])", go),
            ("a.py", "return flask.redirect(request.get_json()['next'])", go),
            ("a.js", "http.get(req.query.url, done);", fetch),
            ("a.js", "https.request(req.query.url, done);", fetch),
            ("a.js", "const r = await axios({ url: req.query.url });", fetch),
            ("a.js", "axios.request({ method: 'get', url: req.body.url })", fetch),
            ("a.js", "await undici.request(req.query.url);", fetch),
            ("a.js", "await undici.fetch(req.query.url);", fetch),
            ("a.py", "requests.get(url=request.json['url'], timeout=5)", fetch),
            ("a.py", "requests.request('GET', request.args['url'])", fetch),
            ("a.php", "$r = Http::get($request->input('url'));", fetch),
            ("a.php", "$r = Http::timeout(5)->get($request->input('url'));", fetch),
            ("a.php", "curl_setopt($ch, CURLOPT_URL, $_GET['url']);", fetch),
            ("a.rb", "HTTParty.get params[:url]", fetch),
            ("a.rb", "Faraday.get(params[:url])", fetch),
            ("a.go", 'http.ServeFile(w, r, filepath.Join(dir, r.FormValue("f")))', path),
            ("a.go", 'c.File("./up/" + c.Query("f"))', path),
            ("a.php", "return response()->download($request->input('f'));", path),
            ("a.php", "return Storage::get($request->input('f'));", path),
            ("a.java", 'File f = new File(request.getParameter("f"));', path),
            ("a.java", 'File f = new File(dir, request.getParameter("f"));', path),
            ("a.java", 'new FileInputStream(dir + request.getParameter("f"))', path),
            ("a.php", 'header("Location: /login?next={$_GET[\'url\']}");', None),
            ("a.php", "return redirect()->route('user', $request->input('id'));", None),
            ("a.rb", 'redirect_to "/users/#{params[:id]}"', None),
            ("a.js", "app.http.get(`/users/${req.params.id}`);", None),
            ("a.js", "axios({ url: API, params: req.query });", None),
            ("a.js", "axios({ url: `${API}/users/${req.params.id}` });", None),
            ("a.py", "requests.request(request.method, URL, data=request.data)", None),
            ("a.php", "$r = Http::get($url, $request->query());", None),
            ("a.js", "log('got req.body.url');", None),
            ("a.php", "$r = Cache::get($request->input('key'));", None),
            ("a.php", "curl_setopt($ch, CURLOPT_POSTFIELDS, $_POST['x']);", None),
            ("a.go", "http.ServeFile(w, r, index)", None),
            ("a.go", 'c.File("index.html")', None),
            ("a.go", 'c.FileAttachment(doc.Path, c.Query("name"))', None),
            ("a.go", 'c.FileAttachment(filepath.Join(DIR, "a.pdf"), c.Param("name"))', None),
            ("a.go", 'c.FileAttachment(c.Query("f"), "x.pdf")', path),
            ("a.go", 'c.FileAttachment(filepath.Join(DIR, c.Query("f")), "x.pdf")', path),
            ("a.php", "readfile($dir . $user->getName() . '/' . $_GET['f']);", path),
            ("a.js", "res.sendFile(path.join(DIR, user.getName(), req.params.f));", path),
            ("a.cs", 'File.ReadAllText(Path.Combine(dir, u.getFileName(), Request.Query["f"]))', path),
            ("a.cs", 'File.ReadAllText(Path.Combine(dir, Path.GetFileName(Request.Query["f"])))', None),
            ("a.js", "fs.readFile(path.BaseDir + req.query.f, cb);", path),
            ("a.js", "fs.createReadStream(targetName(req.params.f)).pipe(res);", path),
            ("a.js", "fs.readFile(getTargetName(req.query.f), cb);", path),
            ("a.php", "return response()->download('c.pdf', $request->input('n'));", None),
            ("a.go", 'c.FileAttachment(c.path, c.Query("name"))', None),
            ("a.java", 'new FileOutputStream(out, "true".equals(request.getParameter("append")))', None),
            ("a.java", 'new FileWriter(dir + request.getParameter("f"), append)', path),
            ("a.js", "const f = new File(chunks, req.body.name);", None),
            ("a.php", "return response()->file($request->query('f'));", path),
            ("a.php", "return Storage::disk('up')->delete($request->input('f'));", path),
            ("a.php", "return Redirect::away($request->input('to'));", go),
            ("a.php", 'return redirect("{$request->input(\'to\')}");', go),
            ("a.php", "$r = Http::post($request->input('url'), $data);", fetch),
            ("a.rb", "RestClient.post(params[:url], data)", fetch),
            ("a.py", "httpx.request(method, request.args['url'])", fetch),
            ("a.js", "axios({ method: 'post', url: API, data: { url: req.body.url } });", None),
            ("a.js", "axios({ photo_url: req.body.url });", None),
            ("a.go", 'c.File(path.Join("./up", path.Base(c.Query("f"))))', None),
            ("a.php", "return response()->file($path, ['X-Name' => $request->input('n')]);", None),
            ("a.php", "return response()->download(storage_path('a.pdf'), $request->input('n'));", None),
            ("a.php", "return Storage::download($doc->path, $request->input('n'));", None),
            ("a.php", "return response()->download(storage_path($request->input('f')), 'a.pdf');", path),
            ("a.go", 'http.ServeFile(w, r, filepath.Join(dir, filepath.Base(r.FormValue("f"))))', None),
            ("a.java", 'File f = new File(dir, FilenameUtils.getName(request.getParameter("f")));', None),
            ("a.java", 'String n = new File(request.getParameter("f")).getName();', None),
            ("a.js", "const f = new File([req.body], 'a.txt');", None),
            # The method of something else, another word, or not the path.
            ("a.js", "res.download(FILE, req.query.name);", None),
            ("a.rb", "File.read(params[:user][:avatar].path)", None),
            ("a.rb", "send_file path, filename: params[:name]", None),
            ("a.js", "res.sendFile(req.params.n, { maxAge: 1, root });", None),
            ("a.js", "const x = open(); go(req.query.x);", None),
            ("a.js", "fs.unlink(old, () => log(req.params.id));", None),
            ("a.js", "fs.unlink(old, function() { next(req.params.id) });", None),
            ("a.py", 'open(FILE, "w").write(request.form["t"])', None),
            ("a.js", "const user = await client.users.fetch(req.params.id);", None),
            ("a.rb", "Rails.cache.fetch(params[:id]) { 1 }", None),
            ("a.js", "const open = req.query.open === '1';", None),
            ("a.js", "const include = req.query.include;", None),
            ("a.py", 'include = request.args.get("include", "")', None),
            ("a.js", 'res.status(400).json({ error: "Request must include req.body.email" });', None),
            ("a.html", '{% include "table.html" with sort=request.GET.sort %}', None),
            ("a.php", "@include('partials.filters', ['q' => $_GET['q']])", None),
            ("a.rb", "CSV.parse(File.read(params[:file].path))", None),
            ("a.rb", "File.open(params[:file].tempfile)", None),
            ("a.py", 'send_file(buf, as_attachment=True, download_name=request.args.get("name"))', None),
            ("a.py", 'FileResponse(path, filename=request.query_params["n"])', None),
            ("a.rb", "send_file @doc.path, disposition: params[:disposition]", None),
            ("a.js", "res.sendFile(req.params.name, { root });", None),
            ("a.py", 'open(safe_join(DIR, request.args["f"]))', None),
            ("a.go", 'os.Open(filepath.Join(dir, filepath.Base(r.FormValue("f"))))', None))
        root = self._repo()
        for number, (name, line, _) in enumerate(cases):
            write(root / str(number) / name, line + "\n")
        found = rp.run("HEAD", root=root)[0]["security_hazards"]
        for number, (name, line, kind) in enumerate(cases):
            with self.subTest(name=name, line=line):
                self.assertEqual([lead["kind"] for lead in found if lead["file"] == f"{number}/{name}"], [kind] if kind else [])

    def test_leads_are_found_in_linear_time(self):
        root = self._repo()
        for line in ("catch" + " " * 100_000, "catch(" * 10_000, ".catch(" * 10_000, "catch\n" * 10_000, "except Exception:" + "\n" * 100_000,
                     "rescue" + "\n" * 100_000, "rescue\n" * 10_000, "# rescue nil\n" * 10_000, ".query('" * 10_000,
                     ".query(`" + "select ${" * 10_000, '.execute(f"' * 10_000, ".innerHTML = '" * 10_000, "yaml.load(" * 10_000,
                     "unserialize(" * 10_000, "os.system('" * 10_000, "os.system('" + "\\'" * 50_000, ".query(\"select $" * 10_000, "insertAdjacentHTML(" * 10_000, ".query('select ' " * 10_000, "execSync(" + " " * 100_000, ".innerHTML =" + " " * 100_000, "shell" + " " * 100_000,
                     "algorithms=[" * 10_000, "alg: " * 10_000, "JWT.decode a, " * 10_000, "render_template_string('" * 10_000, "token=" * 10_000, "token: " + "a" * 200_000,
                     "random.choice(" * 10_000, "token=Random(" * 10_000, "md5(" * 10_000, "hash('md5'," * 10_000, "createHash('md5').update(" * 10_000,
                     "redirect(" * 10_000, "redirect(a, " * 10_000, "fetch(" * 10_000, "open(" * 5_000, "include " * 5_000, "header('location:" * 10_000, "axios({ url: " * 10_000, "Http::a()->" * 10_000, "new File(" * 10_000, "requests.request(a, " * 10_000,
                     "SqlCommand('select " * 10_000, 'Query($"select ' * 10_000, 'Query("select $' * 10_000, "Query<" * 10_000, 'Query("select ' + '" + "' * 20_000, 'Query("select ' + '" + A + "' * 12_000, 'Query("select "+A' * 12_000, "text(f'SELECT " * 10_000, "text('SELECT a FROM b " * 10_000,
                     'getRuntime().exec("' * 10_000, "Access-Control-Allow-Origin" * 10_000, "Access-Control-Allow-Origin req." * 10_000, "cors({ credentials: true, " * 10_000, "cors({" + " " * 100_000,
                     ".catch((" + "a" * 100_000, ".catch(" + " " * 100_000):
            write(root / "a.py", line)
            with self.subTest(line=line[:20]), linear_time.quick(2):
                rp.run("HEAD", root=root)


if __name__ == "__main__":
    unittest.main()
