# Runs rspec-query's SQL module over every SQL string its sql_spec.rb passes to
# it, plus fuzzed strings, and writes the results as JSON. tests/test_sql.py
# checks the Python port against this file, so the two stay in step.
#
#   ruby tests/tools/dump_ruby_corpus.rb /path/to/rspec-query > tests/data/ruby_sql_corpus.json
#
# Needs Ruby 3.3 or newer, as rspec-query does.
require "json"
require "set"
require "strscan"

root = ARGV.fetch(0)
require File.join(root, "lib/rspec/query/sql")
require File.join(root, "lib/rspec/query/version")

SQL = RSpec::Query::SQL
INPUTS = []

# Records each SQL string the spec hands to the SQL module.
class Recorder
  def method_missing(name, sql = nil, *)
    INPUTS << sql.to_s if sql.is_a?(String)
    SQL.public_send(name, sql)
  end

  def respond_to_missing?(*) = true
end

# Just enough RSpec DSL to run the spec file's bodies.
class Stub
  def described_class = Recorder.new
  def context(*, &block) = instance_eval(&block)
  def describe(*, &block) = instance_eval(&block)
  def it(*, &block) = instance_eval(&block)

  def expect(*, &block)
    begin
      block&.call
    rescue StandardError
      nil
    end
    self
  end

  def to(*) = nil
  def not_to(*) = nil
  def eq(*) = nil
  def raise_error(*) = nil
end

module RSpec
  def self.describe(*, &block) = Stub.new.instance_eval(&block)
end

load File.join(root, "spec/sql_spec.rb")

random = Random.new(7)
alphabet = ["(", ")", "'", '"', "`", "[", "]", "\\", "/*", "*/", "--", "$1", "?", ":", "::", ",", ".", " ", "\n",
            "FROM", "JOIN", "WITH", "AS", "UPDATE", "DELETE", "SET", "USING", "INTO", "SELECT", "VALUES", "x", "y", "1", "-", "é", "$q$"]
1500.times { INPUTS << Array.new(random.rand(40)) { alphabet.sample(random:) }.join }

cases = INPUTS.uniq.select { |s| s.dup.force_encoding("UTF-8").valid_encoding? }.map { |s| s.dup.force_encoding("UTF-8") }.map do |sql|
  {
    sql:,
    tables: SQL.tables(sql),
    write_tables: SQL.write_tables(sql),
    operation: SQL.operation(sql).to_s,
    fingerprint: SQL.fingerprint(sql),
    strip_comments: SQL.strip_comments(sql),
  }
end

commit = IO.popen(["git", "-C", root, "rev-parse", "HEAD"], &:read).strip
puts JSON.pretty_generate({ rspec_query: { version: RSpec::Query::VERSION, commit: }, cases: })
