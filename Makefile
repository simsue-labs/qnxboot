.PHONY: test e2e env diagnose clean

test:            ## unit tests: parser, diagnostics, reports (no QNX required)
	python3 -m unittest discover -s tests -v

e2e:             ## build + boot the reference image (needs QNX SDP and QEMU)
	./bin/qnxboot -p examples/selfcheck test

env:
	./bin/qnxboot env

diagnose:        ## replay the captured failure logs through the catalog
	@for f in tests/fixtures/*.log; do echo "== $$f"; ./bin/qnxboot diagnose $$f | head -4; done

clean:
	rm -rf build examples/selfcheck/build __pycache__ qnxbootkit/__pycache__ tests/__pycache__
