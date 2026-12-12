.PHONY: mock web test real docker clean

mock:            ## 假数据跑 40 分钟历史 + 持续模拟
	python3 collector/collector.py --mock --backfill 480 --interval 5 --frames

web:             ## 起看板
	python3 app/main.py --port 8787

test:
	python3 -m unittest tests.test_proto -v

real:            ## 采集真实直播间
	python3 collector/collector.py --room $(ROOM)

docker:
	docker compose up --build

clean:
	rm -rf data/live.db* data/chrome-profile __pycache__ */__pycache__
