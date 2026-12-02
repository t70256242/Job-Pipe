USAGE = """docgen: standalone resume and cover-letter generators

  python -m docgen.resume init  my_resume.json        write a sample to edit
  python -m docgen.resume build my_resume.json --format html --template modern -o resume.html
  python -m docgen.resume tailor my_resume.json --job job_ad.txt -o tailored.html
  python -m docgen.resume import old_resume.md -o my_resume.json

  python -m docgen.letter init  letter.json
  python -m docgen.letter build letter.json --format md -o letter.md

Add --help to any command for its options.
"""

if __name__ == "__main__":
    print(USAGE)
