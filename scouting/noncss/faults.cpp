// Complete search for undetected logical errors of at most W (2 to 5) mechanisms of a detector error model.
//   g++ -O2 -march=native -o faults faults.cpp;  ./faults MODEL.txt W [share] [shares]
// MODEL.txt: one mechanism a line, "obsmask det det ..." (exact_distance.py writes it).
//
// Take a smallest undetected logical error. No proper part of it is undetected. Let m1 be its mechanism of lowest index.
// While detectors are lit, some remaining mechanism contains any given lit detector, so branching on all mechanisms of
// one lit detector is complete. The last two are found together: overlapping pairs are all in a hash table, and a
// disjoint pair splits the lit set, so one of them contains a given lit detector and lies inside the lit set.
// Keys are 64-bit hashes of detector sets. A collision can only add a false hit, which would be reported, never hide one.
// If some lines of MODEL.txt start with "*", only those are tried as m1, and the other mechanisms are then unrestricted: use it
// with one representative of each orbit of a symmetry of the model (exact_distance.py checks the symmetry).
// Shares split the search over m1.
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <map>
#include <random>
#include <sstream>
#include <vector>
using namespace std;
typedef uint64_t u64;
struct Mech { vector<int> d; u64 h; uint32_t o; };
vector<Mech> M; vector<vector<int>> at; vector<u64> zob;
vector<u64> keys; vector<uint32_t> val; u64 mask;           // pair table; key 0 is empty, several entries per key allowed
vector<char> lit; int nlit = 0; long long nodes = 0, found = 0; int m1; bool reps = false;
vector<int> chosen; int best = 99; map<u64, vector<uint32_t>> single;

void put(u64 h, uint32_t o) {
  u64 i = h & mask;
  while (keys[i]) { if (keys[i] == h && val[i] == o) return; i = (i + 1) & mask; }
  keys[i] = h; val[i] = o;
}
bool pairhit(u64 h, uint32_t o) {
  for (u64 i = h & mask; keys[i]; i = (i + 1) & mask) if (keys[i] == h && val[i] != o) return true;
  return false;
}
void flip(int m) { for (int d : M[m].d) { nlit += lit[d] ? -1 : 1; lit[d] ^= 1; } }
int pick() {                                                  // the lit detector with the fewest mechanisms
  int b = -1;
  for (size_t d = 0; d < lit.size(); d++) if (lit[d] && (b < 0 || at[d].size() < at[b].size())) b = d;
  return b;
}
void report(int w) { found++; if (w < best) { best = w; printf("undetected logical error of %d mechanisms, starting", w); for (int m : chosen) printf(" %d", m); puts(""); fflush(stdout); } }
void rec(u64 h, uint32_t o, int used, int W) {
  nodes++;
  if (!nlit) { if (o) report(used); return; }
  auto s = single.find(h);
  if (s != single.end()) for (uint32_t x : s->second) if (x != o) report(used + 1);
  if (used + 2 > W) return;
  int d = pick();
  if (pairhit(h, o)) report(used + 2);
  for (int m : at[d]) {                                       // a disjoint pair
    bool in = true;
    for (int e : M[m].d) if (!lit[e]) { in = false; break; }
    if (!in || (int)M[m].d.size() == nlit) continue;
    auto t = single.find(h ^ M[m].h);
    if (t != single.end()) for (uint32_t x : t->second) if (x != (o ^ M[m].o)) report(used + 2);
  }
  if (used + 3 > W) return;
  for (int m : at[d]) {
    if (reps ? m == m1 : m <= m1) continue;
    flip(m); chosen.push_back(m);
    rec(h ^ M[m].h, o ^ M[m].o, used + 1, W);
    flip(m); chosen.pop_back();
  }
}
int main(int c, char** v) {
  ifstream f(v[1]); int W = atoi(v[2]), share = c > 3 ? atoi(v[3]) : 0, shares = c > 4 ? atoi(v[4]) : 1; string line; int nd = 0;
  map<pair<vector<int>, uint32_t>, int> uniq;
  while (getline(f, line)) { bool star = line[0] == '*'; if (star) line[0] = ' '; reps |= star; stringstream s(line); uint32_t o; s >> o; vector<int> d; int x; while (s >> x) { d.push_back(x); nd = max(nd, x + 1); } sort(d.begin(), d.end()); uniq[{d, o}] |= star; }
  mt19937_64 rng(1); zob.resize(nd); for (auto& z : zob) z = rng(); lit.assign(nd, 0); at.resize(nd);
  vector<int> start; for (auto& [k, star] : uniq) { if (star || !reps) start.push_back(M.size()); Mech m{k.first, 0, k.second}; for (int d : m.d) m.h ^= zob[d]; if (m.d.empty() && m.o) { puts("a single undetected logical mechanism"); return 1; } M.push_back(m); }
  // rare detectors first in each mechanism, so the inside test fails early
  for (size_t i = 0; i < M.size(); i++) { for (int d : M[i].d) at[d].push_back(i); auto& s = single[M[i].h]; if (find(s.begin(), s.end(), M[i].o) == s.end()) s.push_back(M[i].o); }
  size_t pairs = 0; for (auto& a : at) pairs += a.size() * (a.size() - 1) / 2;
  u64 cap = 1; while (cap < pairs * 3 / 2) cap <<= 1; mask = cap - 1; keys.assign(cap, 0); val.assign(cap, 0);
  for (auto& a : at) for (size_t i = 0; i < a.size(); i++) for (size_t j = i + 1; j < a.size(); j++) { u64 h = M[a[i]].h ^ M[a[j]].h; if (h) put(h, M[a[i]].o ^ M[a[j]].o); else if (M[a[i]].o != M[a[j]].o) report(2); }
  fprintf(stderr, "%zu first mechanisms of %zu, %d detectors, %zu pairs, table %llu\n", start.size(), M.size(), nd, pairs, (unsigned long long)cap);
  for (size_t i = share; i < start.size(); i += shares) { m1 = start[i]; flip(m1); chosen = {m1}; rec(M[m1].h, M[m1].o, 1, W); flip(m1); }
  printf("share %d/%d, up to %d mechanisms: %lld undetected logical errors, %lld nodes\n", share, shares, W, found, nodes);
}
