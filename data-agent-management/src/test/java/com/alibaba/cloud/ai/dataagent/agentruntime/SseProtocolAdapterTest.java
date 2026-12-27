/*
 * Copyright 2024-2026 the original author or authors.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     https://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package com.alibaba.cloud.ai.dataagent.agentruntime;

// New file in the DataAgent derivative (Copyright 2026 xentire). See NOTICE and docs/ATTRIBUTION.md.

import com.alibaba.cloud.ai.dataagent.enums.GraphEventType;
import com.alibaba.cloud.ai.dataagent.enums.TextType;
import com.alibaba.cloud.ai.dataagent.vo.GraphNodeResponse;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.codec.ServerSentEvent;
import reactor.core.publisher.Flux;
import reactor.test.StepVerifier;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 协议翻译的回归测试。
 *
 * <p>
 * 这层是"前端零改动"的唯一保障：前端只认 `GraphNodeResponse` + 三种 eventType
 * （默认事件 / complete / error）。这里的断言一旦失效，前端就会出现"转圈不结束"
 * 或者"答案不显示"这类最难排查的问题，所以每个事件类型都要有一条用例。
 */
class SseProtocolAdapterTest {

	private SseProtocolAdapter adapter;

	private AgentRunContext context;

	@BeforeEach
	void setUp() {
		adapter = new SseProtocolAdapter(new ObjectMapper());
		context = new AgentRunContext("7", "c-1", "t-1", "近三个月销售额", false, null, false, false, "tenant-a",
				"user-a", "trace-1");
	}

	@Test
	void nodeOutput_mapsToDefaultEvent() {
		Flux<ServerSentEvent<GraphNodeResponse>> out = adapter.adapt(
				Flux.just(sse("node.output",
						"{\"node\":\"sql_generate\",\"text\":\"SELECT 1\",\"textType\":\"SQL\",\"stepId\":\"s1\",\"attempt\":2}")),
				context);

		StepVerifier.create(out).assertNext(event -> {
			GraphNodeResponse body = event.data();
			assertNull(event.event(), "node.output 必须走默认事件，命名事件会改变前端的分发");
			assertEquals(GraphEventType.NODE_OUTPUT, body.getEventType());
			assertEquals("SELECT 1", body.getText());
			assertEquals(TextType.SQL, body.getTextType());
			// 节点名按前端冻结契约翻译：sql_generate -> SqlGenerateNode（见 NODE_NAMES）
			assertEquals("SqlGenerateNode", body.getNodeName());
			assertEquals("s1", body.getStepId());
			assertEquals(2, body.getAttempt());
			assertEquals("7", body.getAgentId());
			assertEquals("t-1", body.getThreadId());
		}).verifyComplete();
	}

	@Test
	void nodeOutput_reportNode_isTranslatedToFrontendContractName() {
		// 回归：Python 的 NodeName.REPORT 是 "report"，而前端按 "ReportGeneratorNode" 判断
		// "这段 token 是不是报告正文"。名字原样透传会让报告流式通道静默失效：
		// token 照流，但报告区收不到，最终答案要等 run.completed 才一次性出现。
		StepVerifier
			.create(adapter.adapt(Flux.just(sse("node.output",
					"{\"node\":\"report\",\"text\":\"## 结论\",\"textType\":\"MARK_DOWN\"}")), context))
			.assertNext(event -> assertEquals("ReportGeneratorNode", event.data().getNodeName()))
			.verifyComplete();
	}

	@Test
	void nodeOutput_unknownNode_keepsOriginalName() {
		// 后端新增节点（前端还没定义标签）不能因为不在映射表里就丢帧或改名
		StepVerifier
			.create(adapter.adapt(
					Flux.just(sse("node.output", "{\"node\":\"brand_new_node\",\"text\":\"x\"}")), context))
			.assertNext(event -> assertEquals("brand_new_node", event.data().getNodeName()))
			.verifyComplete();
	}

	@Test
	void nodeOutput_withoutText_isDropped() {
		// 老实现里空文本不下发，否则前端会收到大量无意义的空帧
		StepVerifier
			.create(adapter.adapt(Flux.just(sse("node.output", "{\"node\":\"planner\",\"text\":\"\"}")), context))
			.verifyComplete();
	}

	@Test
	void nodeOutput_unknownTextType_fallsBackToText() {
		StepVerifier
			.create(adapter.adapt(Flux.just(sse("node.output", "{\"text\":\"hi\",\"textType\":\"WHATEVER\"}")),
					context))
			.assertNext(event -> assertEquals(TextType.TEXT, event.data().getTextType()))
			.verifyComplete();
	}

	@Test
	void heartbeat_becomesPingComment() {
		// 回归：以前这里 Flux.empty()，心跳被吞掉 → 网关 45s 空闲超时把长耗时节点误杀。
		// 心跳必须往下发一个元素（注释帧），才喂得到 timeout 计时器，同时不进前端 onmessage。
		StepVerifier.create(adapter.adapt(Flux.just(sse("heartbeat", "{\"ts\":1}")), context)).assertNext(event -> {
			assertNull(event.data());
			assertEquals("ping", event.comment());
		}).verifyComplete();
	}

	@Test
	void bareCommentFrame_becomesPingComment() {
		// Python 早期实现发的是裸注释 `: ping`，SSE 解码后既没有 event 也没有 data
		StepVerifier
			.create(adapter.adapt(Flux.just(ServerSentEvent.<String>builder().comment("ping").build()), context))
			.assertNext(event -> assertEquals("ping", event.comment()))
			.verifyComplete();
	}

	@Test
	void humanRequired_mapsToHumanFeedbackEvent() {
		StepVerifier.create(adapter.adapt(Flux.just(sse("human.required", "{}")), context))
			.assertNext(event -> assertEquals(GraphEventType.HUMAN_FEEDBACK_REQUIRED, event.data().getEventType()))
			.verifyComplete();
	}

	@Test
	void runPaused_emitsCompleteEvent() {
		// 挂起也必须让前端关流：否则"等待人工确认"期间前端会一直转圈
		StepVerifier.create(adapter.adapt(Flux.just(sse("run.paused", "{\"threadId\":\"t-1\"}")), context))
			.assertNext(event -> {
				assertEquals("complete", event.event());
				assertTrue(event.data().isComplete());
			})
			.verifyComplete();
	}

	@Test
	void runCompleted_emitsFinalAnswerThenComplete() {
		StepVerifier.create(adapter.adapt(Flux.just(sse("run.completed", "{\"finalAnswer\":\"总销售额 123\"}")), context))
			.assertNext(event -> {
				assertNull(event.event());
				assertEquals(GraphEventType.FINAL_ANSWER, event.data().getEventType());
				assertEquals("总销售额 123", event.data().getText());
			})
			.assertNext(event -> {
				assertEquals("complete", event.event());
				assertTrue(event.data().isComplete());
			})
			.verifyComplete();
	}

	@Test
	void runCompleted_withoutFinalAnswer_onlyCompletes() {
		StepVerifier.create(adapter.adapt(Flux.just(sse("run.completed", "{}")), context))
			.assertNext(event -> assertEquals("complete", event.event()))
			.verifyComplete();
	}

	@Test
	void runFailed_mapsToErrorEvent() {
		StepVerifier.create(adapter.adapt(Flux.just(sse("run.failed", "{\"message\":\"SQL 执行超时\"}")), context))
			.assertNext(event -> {
				assertEquals("error", event.event());
				assertTrue(event.data().isError());
				assertEquals("SQL 执行超时", event.data().getText());
			})
			.verifyComplete();
	}

	@Test
	void runFailed_withoutMessage_usesDefaultText() {
		StepVerifier.create(adapter.adapt(Flux.just(sse("run.failed", "{}")), context))
			.assertNext(event -> assertEquals("分析服务异常", event.data().getText()))
			.verifyComplete();
	}

	@Test
	void malformedPayload_isDroppedWithoutBreakingStream() {
		// 关键：坏帧不能中断整条流，否则后面正常的帧也送不到前端
		StepVerifier
			.create(adapter.adapt(Flux.just(sse("node.output", "not-json"), sse("node.output", "{\"text\":\"ok\"}")),
					context))
			.assertNext(event -> assertEquals("ok", event.data().getText()))
			.verifyComplete();
	}

	@Test
	void unknownEvent_isTreatedAsNodeOutput() {
		// 向前兼容：Agent 侧新增事件类型时，老网关不应该让用户看到空白
		StepVerifier.create(adapter.adapt(Flux.just(sse("run.progress", "{\"text\":\"正在召回 schema\"}")), context))
			.assertNext(event -> {
				assertEquals(GraphEventType.NODE_OUTPUT, event.data().getEventType());
				assertEquals("正在召回 schema", event.data().getText());
			})
			.verifyComplete();
	}

	@Test
	void eventWithoutName_isTreatedAsNodeOutput() {
		ServerSentEvent<String> unnamed = ServerSentEvent.<String>builder("{\"text\":\"hi\"}").build();

		StepVerifier.create(adapter.adapt(Flux.just(unnamed), context))
			.assertNext(event -> assertEquals("hi", event.data().getText()))
			.verifyComplete();
	}

	@Test
	void duplicateSeq_isDropped() {
		// 上游重放：同一个 seq 到达两次，前端只应该看到一次
		Flux<ServerSentEvent<GraphNodeResponse>> out = adapter.adapt(Flux.just(
				sse("node.output", "{\"seq\":5,\"node\":\"report\",\"text\":\"A\"}"),
				sse("node.output", "{\"seq\":5,\"node\":\"report\",\"text\":\"B\"}")), context);

		StepVerifier.create(out).assertNext(event -> assertEquals("A", event.data().getText())).verifyComplete();
	}

	@Test
	void increasingSeq_allFlow() {
		Flux<ServerSentEvent<GraphNodeResponse>> out = adapter.adapt(Flux.just(
				sse("node.output", "{\"seq\":1,\"node\":\"report\",\"text\":\"A\"}"),
				sse("node.output", "{\"seq\":2,\"node\":\"report\",\"text\":\"B\"}")), context);

		StepVerifier.create(out)
			.assertNext(event -> assertEquals("A", event.data().getText()))
			.assertNext(event -> assertEquals("B", event.data().getText()))
			.verifyComplete();
	}

	@Test
	void frameWithoutSeq_isNotDeduped() {
		// 旧上游不带 seq：不能因为缺字段就把整条流吞掉（兼容性优先）
		Flux<ServerSentEvent<GraphNodeResponse>> out = adapter.adapt(Flux.just(
				sse("node.output", "{\"node\":\"report\",\"text\":\"A\"}"),
				sse("node.output", "{\"node\":\"report\",\"text\":\"A\"}")), context);

		StepVerifier.create(out).expectNextCount(2).verifyComplete();
	}

	@Test
	void duplicateTerminal_emitsCompleteOnlyOnce() {
		// seq 不同但都是终态：seq 拦不住，靠 terminal 标记拦。
		// 否则前端会把最终答案渲染两遍、或者收到两次 complete 后误判状态。
		Flux<ServerSentEvent<GraphNodeResponse>> out = adapter.adapt(Flux.just(
				sse("run.completed", "{\"seq\":9,\"finalAnswer\":\"答案\"}"),
				sse("run.completed", "{\"seq\":10,\"finalAnswer\":\"答案\"}")), context);

		// 第一帧展开成 FINAL_ANSWER + complete 两帧，第二帧整体丢弃
		StepVerifier.create(out).expectNextCount(2).verifyComplete();
	}

	@Test
	void resubscribe_doesNotReuseDeduperState() {
		// 回归：deduper 必须是"每订阅一份"。若写在 adapt() 里直接 new，
		// 网关重试第二次订阅时，第一帧会被上一轮的 lastSeq 判成重复而丢掉——
		// 表现是"重连后一个字都不出"，比不去重更难排查。
		Flux<ServerSentEvent<GraphNodeResponse>> out = adapter
			.adapt(Flux.just(sse("node.output", "{\"seq\":1,\"node\":\"report\",\"text\":\"A\"}")), context);

		StepVerifier.create(out).assertNext(event -> assertEquals("A", event.data().getText())).verifyComplete();
		StepVerifier.create(out).assertNext(event -> assertEquals("A", event.data().getText())).verifyComplete();
	}

	private static ServerSentEvent<String> sse(String event, String data) {
		return ServerSentEvent.<String>builder(data).event(event).build();
	}

}
